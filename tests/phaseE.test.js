import crypto from 'node:crypto';
import { describe, it, expect, beforeEach } from 'vitest';
import request from 'supertest';
import { initDatabase, seedDemoData } from '../server/db.js';
import { createApp } from '../server/app.js';

function signWebhookPayload(payloadObj, appSecret) {
  const rawText = JSON.stringify(payloadObj);
  const sig = crypto.createHmac('sha256', appSecret).update(rawText, 'utf8').digest('hex');
  return { rawText, signature: `sha256=${sig}` };
}

function createPhaseEContext({
  dryRun = false,
  whatsappToken = 'test-wa-token',
  whatsappPhoneNumberId = '1234567890',
  whatsappVerifyToken = 'verify-token-abc',
  whatsappAppSecret = 'app-secret-xyz',
  fetchFn = null,
} = {}) {
  const db = initDatabase(':memory:');
  seedDemoData(db);
  const config = {
    port: 3000,
    dryRun,
    dbPath: ':memory:',
    jwtSecret: 'test-only-ephemeral-secret',
    geminiModel: 'gemini-3.8-flash',
    whatsappToken,
    whatsappPhoneNumberId,
    whatsappVerifyToken,
    whatsappAppSecret,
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

describe('Phase E: Live WhatsApp Cloud API, 1-Retry & Verified Webhooks', () => {
  it('sends live messages when DRY_RUN=false, catches 24h window errors, and enforces max 1 manual retry with fresh approval', async () => {
    const outboundCalls = [];
    const mockFetch = async (url, init) => {
      const body = JSON.parse(init.body);
      outboundCalls.push({ url, auth: init.headers.Authorization, body });

      // Fail 24B11IT002 (+919000000102) with Meta 24-hour window error 131047 on first attempt
      if (body.to === '919000000102' && outboundCalls.filter((c) => c.body.to === '919000000102').length === 1) {
        return {
          ok: false,
          status: 400,
          json: async () => ({
            error: {
              code: 131047,
              message: 'Re-engagement message',
              error_data: { details: 'More than 24 hours have passed since the recipient last replied.' },
            },
          }),
        };
      }

      return {
        ok: true,
        status: 200,
        json: async () => ({
          messaging_product: 'whatsapp',
          messages: [{ id: `wamid.test.${outboundCalls.length}` }],
        }),
      };
    };

    const ctx = createPhaseEContext({ dryRun: false, fetchFn: mockFetch });
    const auth1 = await loginAs(ctx.app, 'ananya.rao@university.example');
    const auth2 = await loginAs(ctx.app, 'vikram.nair@university.example');

    const draftsRes = await request(ctx.app)
      .get('/api/drafts')
      .set('Authorization', `Bearer ${auth1.token}`);
    const draftId = draftsRes.body.messages[0].id;

    const previewRes = await request(ctx.app)
      .post('/api/messages/preview')
      .set('Authorization', `Bearer ${auth1.token}`)
      .send({ draftId });

    expect(previewRes.body.dryRun).toBe(false);
    const eligible = previewRes.body.recipients
      .filter((r) => r.eligible)
      .map((r) => ({ rollNo: r.rollNo, renderedText: r.renderedText }));

    const sendRes = await request(ctx.app)
      .post('/api/messages/send')
      .set('Authorization', `Bearer ${auth1.token}`)
      .send({
        draftId,
        contentHash: previewRes.body.contentHash,
        dataFingerprint: previewRes.body.dataFingerprint,
        recipients: eligible,
      });

    expect(sendRes.status).toBe(201);
    expect(sendRes.body.batch.status).toBe('partial_failed');
    expect(sendRes.body.batch.dry_run).toBe(false);

    const byRoll = new Map(sendRes.body.sends.map((s) => [s.roll_no, s]));
    expect(byRoll.get('24B11IT001').status).toBe('accepted');
    expect(byRoll.get('24B11IT001').whatsapp_message_id).toBe('wamid.test.1');

    const failedRow = byRoll.get('24B11IT002');
    expect(failedRow.status).toBe('failed');
    expect(failedRow.error_message).toContain('24-hour WhatsApp messaging window expired');

    // Cross-proctor retry is forbidden/not found
    const crossRetry = await request(ctx.app)
      .post(`/api/messages/sends/${failedRow.id}/retry-approve`)
      .set('Authorization', `Bearer ${auth2.token}`)
      .send({});
    expect(crossRetry.status).toBe(404);

    // Retry without approval is rejected (409)
    const unapprovedRetry = await request(ctx.app)
      .post(`/api/messages/sends/${failedRow.id}/retry`)
      .set('Authorization', `Bearer ${auth1.token}`)
      .send({
        contentHash: 'bogus',
        dataFingerprint: 'bogus',
        renderedText: failedRow.rendered_message,
      });
    expect(unapprovedRetry.status).toBe(409);

    // Leak scanner blocks retry if proctor plants another student's name
    const leakApprove = await request(ctx.app)
      .post(`/api/messages/sends/${failedRow.id}/retry-approve`)
      .set('Authorization', `Bearer ${auth1.token}`)
      .send({ renderedText: `${failedRow.rendered_message} Also Aarav Sharma 24B11IT001` });
    expect(leakApprove.status).toBe(200);

    const leakRetry = await request(ctx.app)
      .post(`/api/messages/sends/${failedRow.id}/retry`)
      .set('Authorization', `Bearer ${auth1.token}`)
      .send({
        contentHash: leakApprove.body.contentHash,
        dataFingerprint: leakApprove.body.dataFingerprint,
        renderedText: leakApprove.body.renderedText,
      });
    expect(leakRetry.status).toBe(422);

    // Clean retry approval & execution succeeds and updates batch status to 'completed'
    const cleanApprove = await request(ctx.app)
      .post(`/api/messages/sends/${failedRow.id}/retry-approve`)
      .set('Authorization', `Bearer ${auth1.token}`)
      .send({ renderedText: failedRow.rendered_message });
    expect(cleanApprove.status).toBe(200);

    const cleanRetry = await request(ctx.app)
      .post(`/api/messages/sends/${failedRow.id}/retry`)
      .set('Authorization', `Bearer ${auth1.token}`)
      .send({
        contentHash: cleanApprove.body.contentHash,
        dataFingerprint: cleanApprove.body.dataFingerprint,
        renderedText: cleanApprove.body.renderedText,
      });
    expect(cleanRetry.status).toBe(200);
    expect(cleanRetry.body.ok).toBe(true);
    expect(cleanRetry.body.send.status).toBe('accepted');
    expect(cleanRetry.body.send.retry_count).toBe(1);

    // Second manual retry is blocked even if status were forced back to failed
    ctx.db.prepare("UPDATE message_sends SET status = 'failed' WHERE id = ?").run(failedRow.id);
    const secondRetryApprove = await request(ctx.app)
      .post(`/api/messages/sends/${failedRow.id}/retry-approve`)
      .set('Authorization', `Bearer ${auth1.token}`)
      .send({});
    expect(secondRetryApprove.status).toBe(400);
  });

  it('returns 503 cleanly in live mode when WhatsApp credentials are missing without exposing secrets', async () => {
    const ctx = createPhaseEContext({
      dryRun: false,
      whatsappToken: '',
      whatsappPhoneNumberId: '',
    });
    const auth1 = await loginAs(ctx.app, 'ananya.rao@university.example');
    const draftsRes = await request(ctx.app)
      .get('/api/drafts')
      .set('Authorization', `Bearer ${auth1.token}`);
    const draftId = draftsRes.body.messages[0].id;

    const previewRes = await request(ctx.app)
      .post('/api/messages/preview')
      .set('Authorization', `Bearer ${auth1.token}`)
      .send({ draftId });

    const eligible = previewRes.body.recipients
      .filter((r) => r.eligible)
      .map((r) => ({ rollNo: r.rollNo, renderedText: r.renderedText }));

    const sendRes = await request(ctx.app)
      .post('/api/messages/send')
      .set('Authorization', `Bearer ${auth1.token}`)
      .send({
        draftId,
        contentHash: previewRes.body.contentHash,
        dataFingerprint: previewRes.body.dataFingerprint,
        recipients: eligible,
      });

    expect(sendRes.status).toBe(503);
    expect(sendRes.body.error).toContain('WHATSAPP_TOKEN');
  });

  it('verifies GET/POST webhooks with HMAC-SHA256, deduplicates delivery statuses, and processes STOP opt-outs per proctor', async () => {
    let wamidCounter = 0;
    const mockFetch = async () => {
      wamidCounter += 1;
      return {
        ok: true,
        status: 200,
        json: async () => ({
          messaging_product: 'whatsapp',
          messages: [{ id: `wamid.hook.${wamidCounter}` }],
        }),
      };
    };

    const ctx = createPhaseEContext({ dryRun: false, fetchFn: mockFetch });
    const auth1 = await loginAs(ctx.app, 'ananya.rao@university.example');
    const auth2 = await loginAs(ctx.app, 'vikram.nair@university.example');

    // 1. GET /webhook challenge verification
    const badVerify = await request(ctx.app)
      .get('/webhook')
      .query({ 'hub.mode': 'subscribe', 'hub.verify_token': 'wrong', 'hub.challenge': '12345' });
    expect(badVerify.status).toBe(403);

    const goodVerify = await request(ctx.app)
      .get('/webhook')
      .query({
        'hub.mode': 'subscribe',
        'hub.verify_token': ctx.config.whatsappVerifyToken,
        'hub.challenge': 'challenge_999',
      });
    expect(goodVerify.status).toBe(200);
    expect(goodVerify.text).toBe('challenge_999');

    // Send a live batch first so we have wamid.hook.1 (24B11IT001)
    const draftsRes = await request(ctx.app)
      .get('/api/drafts')
      .set('Authorization', `Bearer ${auth1.token}`);
    const draftId = draftsRes.body.messages[0].id;
    const previewRes = await request(ctx.app)
      .post('/api/messages/preview')
      .set('Authorization', `Bearer ${auth1.token}`)
      .send({ draftId });
    const eligible = previewRes.body.recipients
      .filter((r) => r.eligible)
      .map((r) => ({ rollNo: r.rollNo, renderedText: r.renderedText }));

    await request(ctx.app)
      .post('/api/messages/send')
      .set('Authorization', `Bearer ${auth1.token}`)
      .send({
        draftId,
        contentHash: previewRes.body.contentHash,
        dataFingerprint: previewRes.body.dataFingerprint,
        recipients: eligible,
      });

    // 2. Unsigned or tampered POST /webhook is rejected (401)
    const unsignedPayload = { entry: [] };
    const unsignedRes = await request(ctx.app)
      .post('/webhook')
      .set('Content-Type', 'application/json')
      .send(unsignedPayload);
    expect(unsignedRes.status).toBe(401);

    // 3. Valid status webhook advances accepted -> delivered -> ignores out-of-order 'sent'
    const deliveredPayload = {
      object: 'whatsapp_business_account',
      entry: [
        {
          changes: [
            {
              value: {
                statuses: [{ id: 'wamid.hook.1', status: 'delivered', timestamp: '1700000001' }],
              },
            },
          ],
        },
      ],
    };
    const signedDelivered = signWebhookPayload(deliveredPayload, ctx.config.whatsappAppSecret);
    const delivRes = await request(ctx.app)
      .post('/webhook')
      .set('Content-Type', 'application/json')
      .set('X-Hub-Signature-256', signedDelivered.signature)
      .send(signedDelivered.rawText);
    expect(delivRes.status).toBe(200);
    expect(delivRes.body.statusesProcessed).toBe(1);

    // Duplicate delivery webhook is ignored
    const dupDelivRes = await request(ctx.app)
      .post('/webhook')
      .set('Content-Type', 'application/json')
      .set('X-Hub-Signature-256', signedDelivered.signature)
      .send(signedDelivered.rawText);
    expect(dupDelivRes.status).toBe(200);
    expect(dupDelivRes.body.statusesProcessed).toBe(0);

    // Out-of-order older status 'sent' does not downgrade 'delivered'
    const sentPayload = {
      object: 'whatsapp_business_account',
      entry: [{ changes: [{ value: { statuses: [{ id: 'wamid.hook.1', status: 'sent' }] } }] }],
    };
    const signedSent = signWebhookPayload(sentPayload, ctx.config.whatsappAppSecret);
    await request(ctx.app)
      .post('/webhook')
      .set('Content-Type', 'application/json')
      .set('X-Hub-Signature-256', signedSent.signature)
      .send(signedSent.rawText);

    const rowAfter = ctx.db
      .prepare("SELECT status FROM message_sends WHERE whatsapp_message_id = 'wamid.hook.1'")
      .get();
    expect(rowAfter.status).toBe('delivered');

    // 4. Incoming STOP message marks 24B11IT001 opted_out=1 and blocks future preview without affecting Proctor 2
    const stopPayload = {
      object: 'whatsapp_business_account',
      entry: [
        {
          changes: [
            {
              value: {
                messages: [
                  {
                    id: 'wamid.inbound.stop1',
                    from: '919000000101',
                    type: 'text',
                    text: { body: 'STOP' },
                  },
                ],
              },
            },
          ],
        },
      ],
    };
    const signedStop = signWebhookPayload(stopPayload, ctx.config.whatsappAppSecret);
    const stopRes = await request(ctx.app)
      .post('/webhook')
      .set('Content-Type', 'application/json')
      .set('X-Hub-Signature-256', signedStop.signature)
      .send(signedStop.rawText);
    expect(stopRes.status).toBe(200);
    expect(stopRes.body.optOutsProcessed).toBe(1);

    const student001 = ctx.db
      .prepare("SELECT opted_out FROM students WHERE roll_no = '24B11IT001'")
      .get();
    expect(student001.opted_out).toBe(1);

    // Proctor 2 audit logs do not contain Proctor 1's STOP opt-out
    const p2Audit = await request(ctx.app)
      .get('/api/proctor/audit-logs')
      .set('Authorization', `Bearer ${auth2.token}`);
    expect(JSON.stringify(p2Audit.body.logs)).not.toContain('24B11IT001');
  });
});
