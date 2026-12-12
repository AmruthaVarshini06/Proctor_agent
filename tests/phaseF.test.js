import crypto from 'node:crypto';
import { describe, it, expect } from 'vitest';
import request from 'supertest';
import { initDatabase, seedDemoData } from '../server/db.js';
import { createApp } from '../server/app.js';
import { buildWhatsAppInteractivePollPayload } from '../server/lib/whatsapp.js';

function signWebhookPayload(payloadObj, appSecret) {
  const rawText = JSON.stringify(payloadObj);
  const sig = crypto.createHmac('sha256', appSecret).update(rawText, 'utf8').digest('hex');
  return { rawText, signature: `sha256=${sig}` };
}

function createPhaseFContext({ dryRun = true, fetchFn = null } = {}) {
  const db = initDatabase(':memory:');
  seedDemoData(db);
  const config = {
    port: 3000,
    dryRun,
    dbPath: ':memory:',
    jwtSecret: 'test-only-ephemeral-secret',
    geminiModel: 'gemini-3.8-flash',
    whatsappToken: 'test-wa-token',
    whatsappPhoneNumberId: '1234567890',
    whatsappVerifyToken: 'verify-token-abc',
    whatsappAppSecret: 'app-secret-xyz',
    whatsappApiVersion: 'v21.0',
  };
  const app = createApp({
    db,
    config,
    whatsappOptions: fetchFn ? { fetchFn } : {},
  });
  return { db, app, config };
}

async function loginAs(app, email) {
  const res = await request(app)
    .post('/api/auth/login')
    .send({ email, password: 'ProctorPass123!' });
  return res.body;
}

describe('Phase F: WhatsApp Interactive Polls, Webhooks, History, Late Flag & Export', () => {
  it('builds WhatsApp reply buttons for <=3 options and interactive list for 4..10 options', () => {
    const btnPayload = buildWhatsAppInteractivePollPayload({
      to: '+919000000101',
      pollRecipientId: 42,
      bodyText: 'Meeting time?',
      options: ['10:00 AM', '2:00 PM', '4:00 PM'],
    });
    expect(btnPayload.type).toBe('interactive');
    expect(btnPayload.interactive.type).toBe('button');
    expect(btnPayload.interactive.action.buttons).toHaveLength(3);
    expect(btnPayload.interactive.action.buttons[1].reply.id).toBe('poll:42:1');

    const listPayload = buildWhatsAppInteractivePollPayload({
      to: '+919000000101',
      pollRecipientId: 77,
      bodyText: 'Preferred day?',
      options: ['Mon', 'Tue', 'Wed', 'Thu'],
    });
    expect(listPayload.interactive.type).toBe('list');
    expect(listPayload.interactive.action.sections[0].rows).toHaveLength(4);
    expect(listPayload.interactive.action.sections[0].rows[3].id).toBe('poll:77:3');
  });

  it('enforces approval hash, idempotency, DRY_RUN simulation, answer_history, late flag, CSV export, and cross-proctor isolation', async () => {
    const ctx = createPhaseFContext({ dryRun: true });
    const auth1 = await loginAs(ctx.app, 'ananya.rao@university.example');
    const auth2 = await loginAs(ctx.app, 'vikram.nair@university.example');

    const draftsRes = await request(ctx.app)
      .get('/api/drafts')
      .set('Authorization', `Bearer ${auth1.token}`);
    const pollId = draftsRes.body.polls[0].id;

    // 1. Preview blocks opted-out 24B11IT003 and leaves 001 & 002 eligible
    const previewRes = await request(ctx.app)
      .post(`/api/polls/${pollId}/preview`)
      .set('Authorization', `Bearer ${auth1.token}`)
      .send({});
    expect(previewRes.status).toBe(200);
    expect(previewRes.body.promptQuestion).toBe('Can I send this poll?');
    expect(previewRes.body.interactiveType).toBe('button');
    expect(previewRes.body.eligibleCount).toBe(2);
    expect(previewRes.body.blockedCount).toBe(1);

    // 2. Removing a recipient without /approve returns 409 requiresReapproval
    const subset = [{ rollNo: '24B11IT001' }];
    const staleSend = await request(ctx.app)
      .post(`/api/polls/${pollId}/send`)
      .set('Authorization', `Bearer ${auth1.token}`)
      .send({
        contentHash: previewRes.body.contentHash,
        dataFingerprint: previewRes.body.dataFingerprint,
        recipients: subset,
      });
    expect(staleSend.status).toBe(409);
    expect(staleSend.body.requiresReapproval).toBe(true);

    // Send full eligible list in DRY_RUN
    const eligible = previewRes.body.recipients
      .filter((r) => r.eligible)
      .map((r) => ({ rollNo: r.rollNo }));

    const sendRes = await request(ctx.app)
      .post(`/api/polls/${pollId}/send`)
      .set('Authorization', `Bearer ${auth1.token}`)
      .send({
        contentHash: previewRes.body.contentHash,
        dataFingerprint: previewRes.body.dataFingerprint,
        recipients: eligible,
      });
    expect(sendRes.status).toBe(201);
    expect(sendRes.body.deduplicated).toBe(false);
    expect(sendRes.body.recipients).toHaveLength(2);

    // Retry / double-click deduplicates
    const dupSend = await request(ctx.app)
      .post(`/api/polls/${pollId}/send`)
      .set('Authorization', `Bearer ${auth1.token}`)
      .send({
        contentHash: previewRes.body.contentHash,
        dataFingerprint: previewRes.body.dataFingerprint,
        recipients: eligible,
      });
    expect(dupSend.status).toBe(200);
    expect(dupSend.body.deduplicated).toBe(true);

    // 3. Simulate reply #1 and reply #2 (overwrite latest while keeping answer_history)
    await request(ctx.app)
      .post(`/api/polls/${pollId}/simulate-reply`)
      .set('Authorization', `Bearer ${auth1.token}`)
      .send({ rollNo: '24B11IT001', optionIndex: 0 });
    await request(ctx.app)
      .post(`/api/polls/${pollId}/simulate-reply`)
      .set('Authorization', `Bearer ${auth1.token}`)
      .send({ rollNo: '24B11IT001', optionIndex: 2 });

    // Simulate unmatched free text reply
    await request(ctx.app)
      .post(`/api/polls/${pollId}/simulate-reply`)
      .set('Authorization', `Bearer ${auth1.token}`)
      .send({ rollNo: '24B11IT002', freeText: 'Can we meet Friday instead?' });

    // Close poll, then simulate late reply from 24B11IT002
    const closeRes = await request(ctx.app)
      .post(`/api/polls/${pollId}/close`)
      .set('Authorization', `Bearer ${auth1.token}`)
      .send({});
    expect(closeRes.status).toBe(200);
    expect(closeRes.body.poll.status).toBe('closed');

    await request(ctx.app)
      .post(`/api/polls/${pollId}/simulate-reply`)
      .set('Authorization', `Bearer ${auth1.token}`)
      .send({ rollNo: '24B11IT002', optionIndex: 1 });

    // Check results
    const resultsRes = await request(ctx.app)
      .get(`/api/polls/${pollId}/results`)
      .set('Authorization', `Bearer ${auth1.token}`);
    expect(resultsRes.status).toBe(200);
    expect(resultsRes.body.summary.respondedCount).toBe(2);
    expect(resultsRes.body.summary.lateCount).toBe(1);
    expect(resultsRes.body.unmatchedReplies).toHaveLength(1);
    expect(resultsRes.body.unmatchedReplies[0].roll_no).toBe('24B11IT002');

    const byRoll = new Map(resultsRes.body.recipients.map((r) => [r.roll_no, r]));
    expect(byRoll.get('24B11IT001').latest_answer_text).toBe('4:00 PM');
    expect(byRoll.get('24B11IT001').answer_history).toHaveLength(2);
    expect(byRoll.get('24B11IT001').late_after_close).toBe(false);

    expect(byRoll.get('24B11IT002').latest_answer_text).toBe('2:00 PM');
    expect(byRoll.get('24B11IT002').late_after_close).toBe(true);
    expect(byRoll.get('24B11IT002').answer_history[0].late).toBe(true);

    // 4. CSV export
    const csvRes = await request(ctx.app)
      .get(`/api/polls/${pollId}/export.csv`)
      .set('Authorization', `Bearer ${auth1.token}`);
    expect(csvRes.status).toBe(200);
    expect(csvRes.headers['content-type']).toContain('text/csv');
    expect(csvRes.text).toContain('24B11IT001,Aarav Sharma');
    expect(csvRes.text).toContain('4:00 PM');
    expect(csvRes.text).toContain('24B11IT002,Diya Reddy');

    // 5. Cross-proctor isolation
    const crossResults = await request(ctx.app)
      .get(`/api/polls/${pollId}/results`)
      .set('Authorization', `Bearer ${auth2.token}`);
    expect(crossResults.status).toBe(404);
    const crossCsv = await request(ctx.app)
      .get(`/api/polls/${pollId}/export.csv`)
      .set('Authorization', `Bearer ${auth2.token}`);
    expect(crossCsv.status).toBe(404);
  });

  it('sends live interactive polls and processes webhook interactive button replies and unmatched texts securely', async () => {
    let wamidSeq = 0;
    const sentPayloads = [];
    const mockFetch = async (_url, init) => {
      wamidSeq += 1;
      sentPayloads.push(JSON.parse(init.body));
      return {
        ok: true,
        status: 200,
        json: async () => ({
          messaging_product: 'whatsapp',
          messages: [{ id: `wamid.poll.${wamidSeq}` }],
        }),
      };
    };

    const ctx = createPhaseFContext({ dryRun: false, fetchFn: mockFetch });
    const auth1 = await loginAs(ctx.app, 'ananya.rao@university.example');
    const draftsRes = await request(ctx.app)
      .get('/api/drafts')
      .set('Authorization', `Bearer ${auth1.token}`);
    const pollId = draftsRes.body.polls[0].id;

    const previewRes = await request(ctx.app)
      .post(`/api/polls/${pollId}/preview`)
      .set('Authorization', `Bearer ${auth1.token}`)
      .send({});
    const eligible = previewRes.body.recipients
      .filter((r) => r.eligible)
      .map((r) => ({ rollNo: r.rollNo }));

    const sendRes = await request(ctx.app)
      .post(`/api/polls/${pollId}/send`)
      .set('Authorization', `Bearer ${auth1.token}`)
      .send({
        contentHash: previewRes.body.contentHash,
        dataFingerprint: previewRes.body.dataFingerprint,
        recipients: eligible,
      });
    expect(sendRes.status).toBe(201);
    expect(sentPayloads).toHaveLength(2);
    expect(sentPayloads[0].type).toBe('interactive');

    const rec001 = sendRes.body.recipients.find((r) => r.roll_no === '24B11IT001');

    // Spoofed phone cannot vote on rec001's poll ID
    const spoofVote = signWebhookPayload(
      {
        entry: [
          {
            changes: [
              {
                value: {
                  messages: [
                    {
                      id: 'wamid.reply.spoof',
                      from: '919999999999',
                      type: 'interactive',
                      interactive: { button_reply: { id: `poll:${rec001.id}:1`, title: '2:00 PM' } },
                    },
                  ],
                },
              },
            ],
          },
        ],
      },
      ctx.config.whatsappAppSecret
    );
    const spoofRes = await request(ctx.app)
      .post('/webhook')
      .set('Content-Type', 'application/json')
      .set('X-Hub-Signature-256', spoofVote.signature)
      .send(spoofVote.rawText);
    expect(spoofRes.body.pollRepliesProcessed).toBe(0);

    // Authentic parent phone vote succeeds
    const validVote = signWebhookPayload(
      {
        entry: [
          {
            changes: [
              {
                value: {
                  messages: [
                    {
                      id: 'wamid.reply.valid1',
                      from: '919000000101',
                      type: 'interactive',
                      interactive: { button_reply: { id: `poll:${rec001.id}:1`, title: '2:00 PM' } },
                    },
                  ],
                },
              },
            ],
          },
        ],
      },
      ctx.config.whatsappAppSecret
    );
    const validRes = await request(ctx.app)
      .post('/webhook')
      .set('Content-Type', 'application/json')
      .set('X-Hub-Signature-256', validVote.signature)
      .send(validVote.rawText);
    expect(validRes.status).toBe(200);
    expect(validRes.body.pollRepliesProcessed).toBe(1);

    // Simulate-reply is disallowed when DRY_RUN=false
    const simBlocked = await request(ctx.app)
      .post(`/api/polls/${pollId}/simulate-reply`)
      .set('Authorization', `Bearer ${auth1.token}`)
      .send({ rollNo: '24B11IT001', optionIndex: 0 });
    expect(simBlocked.status).toBe(400);
  });
});
