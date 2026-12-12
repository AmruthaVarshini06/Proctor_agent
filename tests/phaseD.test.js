import { describe, it, expect, beforeEach } from 'vitest';
import request from 'supertest';
import { initDatabase, seedDemoData } from '../server/db.js';
import { createApp } from '../server/app.js';

function createPhaseDContext() {
  const db = initDatabase(':memory:');
  seedDemoData(db);
  const config = {
    port: 3000,
    dryRun: true,
    dbPath: ':memory:',
    jwtSecret: 'test-only-ephemeral-secret',
    geminiModel: 'gemini-3.8-flash',
  };
  const app = createApp({ db, config });
  return { db, app };
}

async function loginAs(app, email) {
  const res = await request(app)
    .post('/api/auth/login')
    .send({ email, password: 'ProctorPass123!' });
  return res.body;
}

describe('Phase D: Preview, Approval Hash, Idempotent DRY_RUN & Leak Scanner', () => {
  let ctx;

  beforeEach(() => {
    ctx = createPhaseDContext();
  });

  it('blocks opted-out, missing-value, invalid-phone, and unconsented recipients in preview while allowing eligible ones', async () => {
    const auth1 = await loginAs(ctx.app, 'ananya.rao@university.example');

    // Add 24B11IT004 with missing mid2_marks (valid phone & consent)
    await request(ctx.app)
      .post('/api/proctor/students')
      .set('Authorization', `Bearer ${auth1.token}`)
      .send({
        rollNo: '24B11IT004',
        name: 'Sneha Rao',
        parentName: 'Prakash Rao',
        parentPhone: '+919000000104',
        consentConfirmed: true,
        mid1Marks: '22/30',
        mid2Marks: '',
      });

    // Insert 24B11IT005 directly with invalid phone + no consent
    ctx.db
      .prepare(
        `INSERT INTO students (proctor_id, roll_no, name, parent_name, parent_phone, consent_confirmed_at, mid2_marks)
         VALUES (?, '24B11IT005', 'Kiran Das', 'Ravi Das', '12345', NULL, '25/30')`
      )
      .run(auth1.proctor.id);

    const draftRes = await request(ctx.app)
      .post('/api/drafts/messages')
      .set('Authorization', `Bearer ${auth1.token}`)
      .send({
        title: 'Mid-2 Marks Check',
        templateText: '{student_name} ({roll_no}) scored {mid2_marks}.',
        recipientFilter: 'all',
      });
    expect(draftRes.status).toBe(201);

    const previewRes = await request(ctx.app)
      .post('/api/messages/preview')
      .set('Authorization', `Bearer ${auth1.token}`)
      .send({ draftId: draftRes.body.draft.id });

    expect(previewRes.status).toBe(200);
    expect(previewRes.body.promptQuestion).toBe('Can I send this?');
    expect(previewRes.body.dryRun).toBe(true);
    expect(previewRes.body.eligibleCount).toBe(2); // 001 and 002
    expect(previewRes.body.blockedCount).toBe(3); // 003 opted out, 004 missing mid2, 005 no consent

    const byRoll = new Map(previewRes.body.recipients.map((r) => [r.rollNo, r]));
    expect(byRoll.get('24B11IT001').eligible).toBe(true);
    expect(byRoll.get('24B11IT001').renderedText).toContain('Aarav Sharma (24B11IT001) scored 27/30.');
    expect(byRoll.get('24B11IT003').eligible).toBe(false);
    expect(byRoll.get('24B11IT003').blockReason).toContain('opted out');
    expect(byRoll.get('24B11IT004').eligible).toBe(false);
    expect(byRoll.get('24B11IT004').blockReason).toContain('mid2_marks');
    expect(byRoll.get('24B11IT005').eligible).toBe(false);
    expect(byRoll.get('24B11IT005').blockReason).toContain('consent');
  });

  it('requires fresh approval when wording/recipients change OR underlying student data changes after preview', async () => {
    const auth1 = await loginAs(ctx.app, 'ananya.rao@university.example');
    const draftsRes = await request(ctx.app)
      .get('/api/drafts')
      .set('Authorization', `Bearer ${auth1.token}`);
    const draftId = draftsRes.body.messages[0].id;

    const previewRes = await request(ctx.app)
      .post('/api/messages/preview')
      .set('Authorization', `Bearer ${auth1.token}`)
      .send({ draftId });

    const eligible = previewRes.body.recipients.filter((r) => r.eligible);
    const { contentHash, dataFingerprint } = previewRes.body;

    // 1. Edit a recipient's message without re-approving -> must return 409 requiresReapproval
    const tamperedItems = eligible.map((r, idx) =>
      idx === 0 ? { rollNo: r.rollNo, renderedText: `${r.renderedText} Please confirm.` } : { rollNo: r.rollNo, renderedText: r.renderedText }
    );
    const staleWordSend = await request(ctx.app)
      .post('/api/messages/send')
      .set('Authorization', `Bearer ${auth1.token}`)
      .send({
        draftId,
        contentHash,
        dataFingerprint,
        recipients: tamperedItems,
      });
    expect(staleWordSend.status).toBe(409);
    expect(staleWordSend.body.requiresReapproval).toBe(true);

    // 2. Approve the edited payload -> succeeds
    const approveRes = await request(ctx.app)
      .post('/api/messages/approve')
      .set('Authorization', `Bearer ${auth1.token}`)
      .send({ draftId, recipients: tamperedItems });
    expect(approveRes.status).toBe(200);

    // 3. Mutate underlying student marks in DB after approval -> send must return 409 requiresReapproval
    ctx.db
      .prepare("UPDATE students SET mid2_marks = '28/30' WHERE roll_no = '24B11IT001'")
      .run();

    const staleDataSend = await request(ctx.app)
      .post('/api/messages/send')
      .set('Authorization', `Bearer ${auth1.token}`)
      .send({
        draftId,
        contentHash: approveRes.body.contentHash,
        dataFingerprint: approveRes.body.dataFingerprint,
        recipients: tamperedItems,
      });
    expect(staleDataSend.status).toBe(409);
    expect(staleDataSend.body.requiresReapproval).toBe(true);
  });

  it('deduplicates double-click/retry sends using UNIQUE idempotency_key without creating duplicate rows', async () => {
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

    const payload = {
      draftId,
      contentHash: previewRes.body.contentHash,
      dataFingerprint: previewRes.body.dataFingerprint,
      recipients: eligible,
    };

    const firstSend = await request(ctx.app)
      .post('/api/messages/send')
      .set('Authorization', `Bearer ${auth1.token}`)
      .send(payload);
    expect(firstSend.status).toBe(201);
    expect(firstSend.body.deduplicated).toBe(false);
    expect(firstSend.body.sends).toHaveLength(2);
    expect(firstSend.body.sends[0].status).toBe('dry_run_sent');

    // Retry / double click
    const retrySend = await request(ctx.app)
      .post('/api/messages/send')
      .set('Authorization', `Bearer ${auth1.token}`)
      .send(payload);
    expect(retrySend.status).toBe(200);
    expect(retrySend.body.deduplicated).toBe(true);
    expect(retrySend.body.batch.id).toBe(firstSend.body.batch.id);

    const rowCount = ctx.db.prepare('SELECT COUNT(*) AS count FROM message_sends').get().count;
    expect(rowCount).toBe(2);
  });

  it('blocks entire batch in post-render leak scanner when another student name, roll, or phone appears and logs incident', async () => {
    const auth1 = await loginAs(ctx.app, 'ananya.rao@university.example');
    const draftsRes = await request(ctx.app)
      .get('/api/drafts')
      .set('Authorization', `Bearer ${auth1.token}`);
    const draftId = draftsRes.body.messages[0].id;

    const previewRes = await request(ctx.app)
      .post('/api/messages/preview')
      .set('Authorization', `Bearer ${auth1.token}`)
      .send({ draftId });

    const eligible = previewRes.body.recipients.filter((r) => r.eligible);

    // Plant Diya Reddy's name + roll into Aarav Sharma's message, then approve
    const leakedItems = eligible.map((r) =>
      r.rollNo === '24B11IT001'
        ? {
            rollNo: r.rollNo,
            renderedText: `${r.renderedText} Note: Diya Reddy (24B11IT002) phone +919000000102`,
          }
        : { rollNo: r.rollNo, renderedText: r.renderedText }
    );

    const approveRes = await request(ctx.app)
      .post('/api/messages/approve')
      .set('Authorization', `Bearer ${auth1.token}`)
      .send({ draftId, recipients: leakedItems });
    expect(approveRes.status).toBe(200);

    const blockedSend = await request(ctx.app)
      .post('/api/messages/send')
      .set('Authorization', `Bearer ${auth1.token}`)
      .send({
        draftId,
        contentHash: approveRes.body.contentHash,
        dataFingerprint: approveRes.body.dataFingerprint,
        recipients: leakedItems,
      });
    expect(blockedSend.status).toBe(422);
    expect(blockedSend.body.leaks.length).toBeGreaterThan(0);

    // Zero message_sends created for entire batch (even 24B11IT002 which had no leak!)
    const sendsCount = ctx.db.prepare('SELECT COUNT(*) AS count FROM message_sends').get().count;
    expect(sendsCount).toBe(0);

    const audit = ctx.db
      .prepare("SELECT action, details_json FROM audit_logs WHERE proctor_id = ? AND action = 'LEAK_SCANNER_BLOCKED'")
      .get(auth1.proctor.id);
    expect(audit).toBeTruthy();
    expect(audit.details_json).toContain('24B11IT001');
  });

  it('supports proctor opt-out toggle and enforces strict cross-proctor isolation', async () => {
    const auth1 = await loginAs(ctx.app, 'ananya.rao@university.example');
    const auth2 = await loginAs(ctx.app, 'vikram.nair@university.example');

    // Proctor 1 opts out 24B11IT002
    const optOutRes = await request(ctx.app)
      .post('/api/proctor/students/24B11IT002/opt-out')
      .set('Authorization', `Bearer ${auth1.token}`)
      .send({ optedOut: true });
    expect(optOutRes.status).toBe(200);
    expect(optOutRes.body.optedOut).toBe(true);

    // Proctor 2 cannot opt out Proctor 1's student
    const crossOptOut = await request(ctx.app)
      .post('/api/proctor/students/24B11IT001/opt-out')
      .set('Authorization', `Bearer ${auth2.token}`)
      .send({ optedOut: true });
    expect(crossOptOut.status).toBe(404);

    // Preview for Proctor 1 now shows only 1 eligible student (001)
    const draftsRes = await request(ctx.app)
      .get('/api/drafts')
      .set('Authorization', `Bearer ${auth1.token}`);
    const draftId = draftsRes.body.messages[0].id;

    const previewRes = await request(ctx.app)
      .post('/api/messages/preview')
      .set('Authorization', `Bearer ${auth1.token}`)
      .send({ draftId });
    expect(previewRes.body.eligibleCount).toBe(1);

    // Proctor 2 cannot preview Proctor 1's draft
    const crossPreview = await request(ctx.app)
      .post('/api/messages/preview')
      .set('Authorization', `Bearer ${auth2.token}`)
      .send({ draftId });
    expect(crossPreview.status).toBe(404);
  });
});
