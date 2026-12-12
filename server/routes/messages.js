import express from 'express';
import { getOwnedStudentsForProctor } from '../lib/agentTools.js';
import { isRollOwnedByRanges } from '../lib/rollNumbers.js';
import { validateParentPhone } from '../lib/phone.js';
import { maskPhone } from '../lib/mask.js';
import { sendWhatsAppTextMessage } from '../lib/whatsapp.js';
import {
  buildPreviewRecipients,
  computeApprovalHash,
  computeDataFingerprint,
  filterStudentsForDraft,
  scanBatchForLeaks,
} from '../lib/messageRenderer.js';

function sanitizeSendRow(row) {
  const { parent_phone, retry_approval_hash: _unused, ...rest } = row;
  return {
    ...rest,
    parent_phone_masked: maskPhone(parent_phone),
  };
}

function recomputeBatchStatus(db, batchId) {
  const rows = db.prepare('SELECT status FROM message_sends WHERE batch_id = ?').all(batchId);
  const failedCount = rows.filter((r) => r.status === 'failed').length;
  const pendingCount = rows.filter((r) => r.status === 'pending').length;
  if (pendingCount > 0) return 'sending';
  if (failedCount === 0) return 'completed';
  if (failedCount < rows.length) return 'partial_failed';
  return 'failed';
}

export function createMessagesRouter({ db, config, requireAuth, whatsappOptions = {} }) {
  const router = express.Router();
  router.use(requireAuth);

  const insertAudit = db.prepare(
    'INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)'
  );

  router.post('/preview', (req, res) => {
    const draftId = Number(req.body?.draftId);
    const useTranslated = Boolean(req.body?.useTranslated);

    if (!Number.isInteger(draftId) || draftId <= 0) {
      return res.status(400).json({ error: 'Valid draftId is required.' });
    }

    const draft = db
      .prepare('SELECT * FROM message_drafts WHERE id = ? AND proctor_id = ?')
      .get(draftId, req.proctor.id);
    if (!draft) {
      return res.status(404).json({ error: 'Message draft not found.' });
    }
    if (draft.status === 'cancelled') {
      return res.status(400).json({ error: 'This draft was cancelled due to a roll range change.' });
    }

    const templateText =
      useTranslated && draft.translated_text
        ? draft.translated_text
        : typeof req.body?.customTemplateText === 'string' && req.body.customTemplateText.trim()
        ? req.body.customTemplateText.trim()
        : draft.template_text;

    const { students } = getOwnedStudentsForProctor(db, req.proctor.id);
    const preview = buildPreviewRecipients({
      draft,
      templateText,
      ownedStudents: students,
      proctor: req.proctor,
    });

    return res.json({
      draft: {
        id: draft.id,
        title: draft.title,
        status: draft.status,
        recipient_filter: draft.recipient_filter,
        template_text: templateText,
      },
      dryRun: config.dryRun,
      promptQuestion: 'Can I send this?',
      ...preview,
    });
  });

  // Compute fresh approval hash after proctor edits/removes individual preview rows.
  router.post('/approve', (req, res) => {
    const draftId = Number(req.body?.draftId);
    const items = Array.isArray(req.body?.recipients) ? req.body.recipients : [];

    if (!Number.isInteger(draftId) || draftId <= 0) {
      return res.status(400).json({ error: 'Valid draftId is required.' });
    }

    const draft = db
      .prepare('SELECT * FROM message_drafts WHERE id = ? AND proctor_id = ?')
      .get(draftId, req.proctor.id);
    if (!draft) {
      return res.status(404).json({ error: 'Message draft not found.' });
    }
    if (draft.status === 'cancelled') {
      return res.status(400).json({ error: 'Cannot approve a cancelled draft.' });
    }
    if (items.length === 0) {
      return res.status(400).json({ error: 'Select at least one recipient to approve.' });
    }

    const { ranges, students } = getOwnedStudentsForProctor(db, req.proctor.id);
    const studentByRoll = new Map(students.map((s) => [s.roll_no, s]));
    const matching = filterStudentsForDraft(students, draft);

    const validatedItems = [];
    const seenRolls = new Set();
    for (const item of items) {
      const ownership = isRollOwnedByRanges(item?.rollNo, ranges);
      if (!ownership.valid || !ownership.owned) {
        return res.status(403).json({ error: `Roll ${item?.rollNo} is not owned by you.` });
      }
      if (seenRolls.has(ownership.normalized)) {
        return res.status(400).json({ error: `Duplicate recipient roll number ${ownership.normalized}.` });
      }
      seenRolls.add(ownership.normalized);

      const student = studentByRoll.get(ownership.normalized);
      if (!student) {
        return res.status(400).json({ error: `Student ${ownership.normalized} not found.` });
      }
      if (student.opted_out) {
        return res.status(400).json({ error: `Student ${student.roll_no}'s parent has opted out.` });
      }
      if (!student.consent_confirmed_at) {
        return res.status(400).json({ error: `Consent not confirmed for ${student.roll_no}.` });
      }
      const phoneCheck = validateParentPhone(student.parent_phone);
      if (!phoneCheck.valid) {
        return res.status(400).json({ error: `Invalid phone for ${student.roll_no}: ${phoneCheck.reason}` });
      }
      const renderedText = String(item?.renderedText || '').trim();
      if (!renderedText) {
        return res.status(400).json({ error: `Message text cannot be empty for ${student.roll_no}.` });
      }

      validatedItems.push({
        rollNo: student.roll_no,
        parentPhone: phoneCheck.normalized,
        renderedText,
      });
    }

    const contentHash = computeApprovalHash(validatedItems);
    const dataFingerprint = computeDataFingerprint(matching);

    db.prepare(
      "UPDATE message_drafts SET content_hash = ?, status = CASE WHEN status = 'draft' THEN 'approved' ELSE status END, updated_at = datetime('now') WHERE id = ? AND proctor_id = ?"
    ).run(contentHash, draftId, req.proctor.id);

    return res.json({
      contentHash,
      dataFingerprint,
      approvedCount: validatedItems.length,
    });
  });

  router.post('/send', async (req, res) => {
    const draftId = Number(req.body?.draftId);
    const submittedHash = String(req.body?.contentHash || '').trim();
    const submittedFingerprint = String(req.body?.dataFingerprint || '').trim();
    const items = Array.isArray(req.body?.recipients) ? req.body.recipients : [];

    if (!Number.isInteger(draftId) || draftId <= 0 || !submittedHash || !submittedFingerprint) {
      return res.status(400).json({ error: 'Preview and approval are required before sending.' });
    }
    if (items.length === 0) {
      return res.status(400).json({ error: 'At least one eligible recipient is required.' });
    }

    const draft = db
      .prepare('SELECT * FROM message_drafts WHERE id = ? AND proctor_id = ?')
      .get(draftId, req.proctor.id);
    if (!draft) {
      return res.status(404).json({ error: 'Message draft not found.' });
    }
    if (draft.status === 'cancelled') {
      return res.status(400).json({ error: 'This draft was cancelled due to a roll range change.' });
    }

    // 1. Recheck roll ownership, opt-out, consent, and phone against current DB state.
    const { ranges, students } = getOwnedStudentsForProctor(db, req.proctor.id);
    const studentByRoll = new Map(students.map((s) => [s.roll_no, s]));
    const matching = filterStudentsForDraft(students, draft);

    const currentFingerprint = computeDataFingerprint(matching);
    if (currentFingerprint !== submittedFingerprint) {
      return res.status(409).json({
        error: 'Student data changed after preview. Please run a fresh preview and approve again.',
        requiresReapproval: true,
      });
    }

    const finalItems = [];
    const seenSendRolls = new Set();
    for (const item of items) {
      const ownership = isRollOwnedByRanges(item?.rollNo, ranges);
      if (!ownership.valid || !ownership.owned) {
        return res.status(403).json({ error: `Roll ${item?.rollNo} is outside your allotted ranges.` });
      }
      if (seenSendRolls.has(ownership.normalized)) {
        return res.status(400).json({ error: `Duplicate recipient roll number ${ownership.normalized}.` });
      }
      seenSendRolls.add(ownership.normalized);

      const student = studentByRoll.get(ownership.normalized);
      if (!student) {
        return res.status(400).json({ error: `Student ${ownership.normalized} no longer exists.` });
      }
      if (student.opted_out) {
        return res.status(400).json({ error: `Parent of ${student.roll_no} is opted out.` });
      }
      if (!student.consent_confirmed_at) {
        return res.status(400).json({ error: `Parent consent missing for ${student.roll_no}.` });
      }

      const phoneCheck = validateParentPhone(student.parent_phone);
      if (!phoneCheck.valid) {
        return res.status(400).json({ error: `Invalid parent phone for ${student.roll_no}.` });
      }

      const renderedText = String(item?.renderedText || '').trim();
      if (!renderedText) {
        return res.status(400).json({ error: `Message cannot be empty for ${student.roll_no}.` });
      }

      finalItems.push({
        studentId: student.id,
        rollNo: student.roll_no,
        parentPhone: phoneCheck.normalized,
        renderedText,
      });
    }

    // 2. Verify wording/recipient approval hash matches the exact rendered payload.
    const recomputedHash = computeApprovalHash(finalItems);
    if (recomputedHash !== submittedHash) {
      return res.status(409).json({
        error: 'Message wording or recipients changed after preview. Please approve the updated preview before sending.',
        requiresReapproval: true,
      });
    }

    // 3. Idempotency check: prevent duplicate batch send on double-click, refresh, or retry.
    const existingBatch = db
      .prepare(
        "SELECT id, title, status, dry_run, recipient_count, created_at FROM message_batches WHERE proctor_id = ? AND draft_id = ? AND content_hash = ? AND status != 'blocked_leak'"
      )
      .get(req.proctor.id, draftId, recomputedHash);

    if (existingBatch) {
      const existingSends = db
        .prepare(
          'SELECT id, roll_no, parent_phone, rendered_message, whatsapp_message_id, status, error_message, retry_count, created_at, updated_at FROM message_sends WHERE batch_id = ? AND proctor_id = ? ORDER BY roll_no ASC'
        )
        .all(existingBatch.id, req.proctor.id)
        .map(sanitizeSendRow);

      return res.json({
        ok: true,
        deduplicated: true,
        batch: { ...existingBatch, dry_run: Boolean(existingBatch.dry_run) },
        sends: existingSends,
      });
    }

    // 4. Post-render Leak Scanner: block the entire batch if any message contains another student's PII.
    const externalStudents = db
      .prepare('SELECT roll_no, name, parent_phone FROM students WHERE proctor_id != ?')
      .all(req.proctor.id);
    const leakResult = scanBatchForLeaks(finalItems, students, req.proctor, externalStudents);
    if (!leakResult.clean) {
      db.transaction(() => {
        db.prepare(
          `INSERT INTO message_batches (proctor_id, draft_id, title, content_hash, status, dry_run, recipient_count)
           VALUES (?, ?, ?, ?, 'blocked_leak', ?, ?)`
        ).run(
          req.proctor.id,
          draftId,
          draft.title,
          recomputedHash,
          config.dryRun ? 1 : 0,
          finalItems.length
        );

        insertAudit.run(
          req.proctor.id,
          'LEAK_SCANNER_BLOCKED',
          JSON.stringify({
            draftId,
            leakCount: leakResult.leaks.length,
            affectedRolls: leakResult.leaks.map((l) => l.targetRollNo),
          })
        );
      })();

      return res.status(422).json({
        error: 'Leak scanner blocked this entire batch because a rendered message contained another student\'s details.',
        leaks: leakResult.leaks,
      });
    }

    // 5A. DRY_RUN mode: execute atomically without calling external APIs.
    if (config.dryRun) {
      const sendTx = db.transaction(() => {
        const batchResult = db
          .prepare(
            `INSERT INTO message_batches (proctor_id, draft_id, title, content_hash, status, dry_run, recipient_count)
             VALUES (?, ?, ?, ?, 'completed', 1, ?)`
          )
          .run(req.proctor.id, draftId, draft.title, recomputedHash, finalItems.length);

        const batchId = Number(batchResult.lastInsertRowid);
        const insertSend = db.prepare(
          `INSERT INTO message_sends (
            batch_id, proctor_id, student_id, roll_no, parent_phone,
            rendered_message, idempotency_key, status
          ) VALUES (?, ?, ?, ?, ?, ?, ?, 'dry_run_sent')`
        );

        for (const item of finalItems) {
          const idempotencyKey = `msg:${req.proctor.id}:draft:${draftId}:hash:${recomputedHash}:roll:${item.rollNo}`;
          insertSend.run(
            batchId,
            req.proctor.id,
            item.studentId,
            item.rollNo,
            item.parentPhone,
            item.renderedText,
            idempotencyKey
          );
        }

        db.prepare(
          "UPDATE message_drafts SET status = 'sent', content_hash = ?, updated_at = datetime('now') WHERE id = ? AND proctor_id = ?"
        ).run(recomputedHash, draftId, req.proctor.id);

        insertAudit.run(
          req.proctor.id,
          'MESSAGE_BATCH_DRY_RUN',
          JSON.stringify({
            batchId,
            draftId,
            recipientCount: finalItems.length,
            recipients: finalItems.map((i) => ({
              rollNo: i.rollNo,
              phoneMasked: maskPhone(i.parentPhone),
            })),
          })
        );

        return batchId;
      });

      const batchId = sendTx();
      const batch = db
        .prepare('SELECT id, title, status, dry_run, recipient_count, created_at FROM message_batches WHERE id = ? AND proctor_id = ?')
        .get(batchId, req.proctor.id);
      const sends = db
        .prepare('SELECT id, roll_no, parent_phone, rendered_message, whatsapp_message_id, status, error_message, retry_count, created_at, updated_at FROM message_sends WHERE batch_id = ? AND proctor_id = ? ORDER BY roll_no ASC')
        .all(batchId, req.proctor.id)
        .map(sanitizeSendRow);

      return res.status(201).json({
        ok: true,
        deduplicated: false,
        batch: { ...batch, dry_run: Boolean(batch.dry_run) },
        sends,
      });
    }

    // 5B. Live Meta WhatsApp Cloud API mode (DRY_RUN=false)
    if (!config.whatsappToken || !config.whatsappPhoneNumberId) {
      return res.status(503).json({
        error: 'Live WhatsApp sending requires WHATSAPP_TOKEN and WHATSAPP_PHONE_NUMBER_ID in .env.',
      });
    }

    // Reserve batch & pending rows atomically before outbound API calls so retries/double-clicks cannot duplicate.
    const reserveTx = db.transaction(() => {
      const batchResult = db
        .prepare(
          `INSERT INTO message_batches (proctor_id, draft_id, title, content_hash, status, dry_run, recipient_count)
           VALUES (?, ?, ?, ?, 'sending', 0, ?)`
        )
        .run(req.proctor.id, draftId, draft.title, recomputedHash, finalItems.length);

      const batchId = Number(batchResult.lastInsertRowid);
      const insertSend = db.prepare(
        `INSERT INTO message_sends (
          batch_id, proctor_id, student_id, roll_no, parent_phone,
          rendered_message, idempotency_key, status
        ) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending')`
      );

      const reservedRows = [];
      for (const item of finalItems) {
        const idempotencyKey = `msg:${req.proctor.id}:draft:${draftId}:hash:${recomputedHash}:roll:${item.rollNo}`;
        const sendRes = insertSend.run(
          batchId,
          req.proctor.id,
          item.studentId,
          item.rollNo,
          item.parentPhone,
          item.renderedText,
          idempotencyKey
        );
        reservedRows.push({
          sendId: Number(sendRes.lastInsertRowid),
          ...item,
        });
      }

      db.prepare(
        "UPDATE message_drafts SET status = 'sent', content_hash = ?, updated_at = datetime('now') WHERE id = ? AND proctor_id = ?"
      ).run(recomputedHash, draftId, req.proctor.id);

      return { batchId, reservedRows };
    });

    const { batchId, reservedRows } = reserveTx();

    const markAccepted = db.prepare(
      "UPDATE message_sends SET status = 'accepted', whatsapp_message_id = ?, error_message = '', updated_at = datetime('now') WHERE id = ? AND proctor_id = ?"
    );
    const markFailed = db.prepare(
      "UPDATE message_sends SET status = 'failed', error_message = ?, updated_at = datetime('now') WHERE id = ? AND proctor_id = ?"
    );

    let acceptedCount = 0;
    let failedCount = 0;

    for (const row of reservedRows) {
      // Recheck roll ownership & opt-out immediately prior to each outbound send
      const freshOwned = getOwnedStudentsForProctor(db, req.proctor.id);
      const freshStudent = freshOwned.students.find((s) => s.roll_no === row.rollNo);
      const freshPhone = freshStudent ? validateParentPhone(freshStudent.parent_phone) : { valid: false };

      if (!freshStudent || freshStudent.opted_out || !freshStudent.consent_confirmed_at || !freshPhone.valid) {
        const reason = !freshStudent
          ? 'Roll number no longer owned.'
          : freshStudent.opted_out
          ? 'Parent opted out prior to send.'
          : !freshStudent.consent_confirmed_at
          ? 'Consent missing.'
          : 'Invalid parent phone.';
        markFailed.run(reason, row.sendId, req.proctor.id);
        failedCount += 1;
        continue;
      }

      const sendOutcome = await sendWhatsAppTextMessage({
        token: config.whatsappToken,
        phoneNumberId: config.whatsappPhoneNumberId,
        apiVersion: config.whatsappApiVersion,
        to: freshPhone.normalized,
        body: row.renderedText,
        fetchFn: whatsappOptions.fetchFn,
      });

      if (sendOutcome.ok) {
        markAccepted.run(sendOutcome.messageId, row.sendId, req.proctor.id);
        acceptedCount += 1;
      } else {
        markFailed.run(sendOutcome.errorMessage, row.sendId, req.proctor.id);
        failedCount += 1;
      }
    }

    const finalBatchStatus =
      failedCount === 0 ? 'completed' : acceptedCount > 0 ? 'partial_failed' : 'failed';

    db.transaction(() => {
      db.prepare('UPDATE message_batches SET status = ? WHERE id = ? AND proctor_id = ?').run(
        finalBatchStatus,
        batchId,
        req.proctor.id
      );

      insertAudit.run(
        req.proctor.id,
        'MESSAGE_BATCH_LIVE_SENT',
        JSON.stringify({
          batchId,
          draftId,
          batchStatus: finalBatchStatus,
          acceptedCount,
          failedCount,
          recipients: reservedRows.map((r) => ({
            rollNo: r.rollNo,
            phoneMasked: maskPhone(r.parentPhone),
          })),
        })
      );
    })();

    const batch = db
      .prepare('SELECT id, title, status, dry_run, recipient_count, created_at FROM message_batches WHERE id = ? AND proctor_id = ?')
      .get(batchId, req.proctor.id);
    const sends = db
      .prepare('SELECT id, roll_no, parent_phone, rendered_message, whatsapp_message_id, status, error_message, retry_count, created_at, updated_at FROM message_sends WHERE batch_id = ? AND proctor_id = ? ORDER BY roll_no ASC')
      .all(batchId, req.proctor.id)
      .map(sanitizeSendRow);

    return res.status(201).json({
      ok: true,
      deduplicated: false,
      batch: { ...batch, dry_run: Boolean(batch.dry_run) },
      sends,
    });
  });

  // Approve 1 manual retry for a failed message send
  router.post('/sends/:sendId/retry-approve', (req, res) => {
    const sendId = Number(req.params.sendId);
    if (!Number.isInteger(sendId) || sendId <= 0) {
      return res.status(400).json({ error: 'Valid sendId is required.' });
    }

    const sendRow = db
      .prepare('SELECT * FROM message_sends WHERE id = ? AND proctor_id = ?')
      .get(sendId, req.proctor.id);
    if (!sendRow) {
      return res.status(404).json({ error: 'Send record not found.' });
    }
    if (sendRow.status !== 'failed') {
      return res.status(400).json({ error: 'Only failed messages can be retried.' });
    }
    if (sendRow.retry_count >= 1) {
      return res.status(400).json({ error: 'Maximum 1 manual retry per failed recipient has already been used.' });
    }

    const { ranges, students } = getOwnedStudentsForProctor(db, req.proctor.id);
    const ownership = isRollOwnedByRanges(sendRow.roll_no, ranges);
    if (!ownership.valid || !ownership.owned) {
      return res.status(403).json({ error: `Roll ${sendRow.roll_no} is no longer in your allotted ranges.` });
    }

    const student = students.find((s) => s.roll_no === sendRow.roll_no);
    if (!student) {
      return res.status(400).json({ error: `Student ${sendRow.roll_no} not found.` });
    }
    if (student.opted_out) {
      return res.status(400).json({ error: `Parent of ${student.roll_no} has opted out.` });
    }
    if (!student.consent_confirmed_at) {
      return res.status(400).json({ error: `Parent consent not confirmed for ${student.roll_no}.` });
    }
    const phoneCheck = validateParentPhone(student.parent_phone);
    if (!phoneCheck.valid) {
      return res.status(400).json({ error: `Invalid parent phone for ${student.roll_no}.` });
    }

    const renderedText =
      typeof req.body?.renderedText === 'string' && req.body.renderedText.trim()
        ? req.body.renderedText.trim()
        : sendRow.rendered_message;

    const contentHash = computeApprovalHash([
      { rollNo: student.roll_no, parentPhone: phoneCheck.normalized, renderedText },
    ]);
    const dataFingerprint = computeDataFingerprint([student]);

    db.prepare(
      "UPDATE message_sends SET retry_approval_hash = ?, updated_at = datetime('now') WHERE id = ? AND proctor_id = ?"
    ).run(contentHash, sendId, req.proctor.id);

    return res.json({
      sendId,
      rollNo: student.roll_no,
      studentName: student.name,
      parentName: student.parent_name,
      parentPhone: phoneCheck.normalized,
      renderedText,
      contentHash,
      dataFingerprint,
      dryRun: config.dryRun,
      promptQuestion: 'Can I retry sending this message?',
    });
  });

  // Execute the single manual retry after fresh approval
  router.post('/sends/:sendId/retry', async (req, res) => {
    const sendId = Number(req.params.sendId);
    const submittedHash = String(req.body?.contentHash || '').trim();
    const submittedFingerprint = String(req.body?.dataFingerprint || '').trim();
    const renderedText = String(req.body?.renderedText || '').trim();

    if (!Number.isInteger(sendId) || sendId <= 0 || !submittedHash || !submittedFingerprint || !renderedText) {
      return res.status(400).json({ error: 'Fresh retry approval is required before retrying.' });
    }

    const sendRow = db
      .prepare('SELECT * FROM message_sends WHERE id = ? AND proctor_id = ?')
      .get(sendId, req.proctor.id);
    if (!sendRow) {
      return res.status(404).json({ error: 'Send record not found.' });
    }
    if (sendRow.status !== 'failed') {
      return res.status(400).json({ error: 'Only failed messages can be retried.' });
    }
    if (sendRow.retry_count >= 1) {
      return res.status(400).json({ error: 'Maximum 1 manual retry per failed recipient has already been used.' });
    }

    const { ranges, students } = getOwnedStudentsForProctor(db, req.proctor.id);
    const ownership = isRollOwnedByRanges(sendRow.roll_no, ranges);
    if (!ownership.valid || !ownership.owned) {
      return res.status(403).json({ error: `Roll ${sendRow.roll_no} is outside your allotted ranges.` });
    }

    const student = students.find((s) => s.roll_no === sendRow.roll_no);
    if (!student) {
      return res.status(400).json({ error: `Student ${sendRow.roll_no} not found.` });
    }
    if (student.opted_out) {
      return res.status(400).json({ error: `Parent of ${student.roll_no} is opted out.` });
    }
    if (!student.consent_confirmed_at) {
      return res.status(400).json({ error: `Parent consent missing for ${student.roll_no}.` });
    }
    const phoneCheck = validateParentPhone(student.parent_phone);
    if (!phoneCheck.valid) {
      return res.status(400).json({ error: `Invalid parent phone for ${student.roll_no}.` });
    }

    const currentFingerprint = computeDataFingerprint([student]);
    if (currentFingerprint !== submittedFingerprint) {
      return res.status(409).json({
        error: 'Student data changed after retry preview. Please approve retry again.',
        requiresReapproval: true,
      });
    }

    const recomputedHash = computeApprovalHash([
      { rollNo: student.roll_no, parentPhone: phoneCheck.normalized, renderedText },
    ]);
    if (recomputedHash !== submittedHash || sendRow.retry_approval_hash !== recomputedHash) {
      return res.status(409).json({
        error: 'Message wording changed or was not approved for retry. Please approve retry again.',
        requiresReapproval: true,
      });
    }

    const externalStudents = db
      .prepare('SELECT roll_no, name, parent_phone FROM students WHERE proctor_id != ?')
      .all(req.proctor.id);
    const leakResult = scanBatchForLeaks(
      [{ rollNo: student.roll_no, parentPhone: phoneCheck.normalized, renderedText }],
      students,
      req.proctor,
      externalStudents
    );
    if (!leakResult.clean) {
      insertAudit.run(
        req.proctor.id,
        'LEAK_SCANNER_BLOCKED',
        JSON.stringify({
          sendId,
          rollNo: student.roll_no,
          leakCount: leakResult.leaks.length,
        })
      );
      return res.status(422).json({
        error: 'Leak scanner blocked this retry because the message contained another student\'s details.',
        leaks: leakResult.leaks,
      });
    }

    if (!config.dryRun && (!config.whatsappToken || !config.whatsappPhoneNumberId)) {
      return res.status(503).json({
        error: 'Live WhatsApp sending requires WHATSAPP_TOKEN and WHATSAPP_PHONE_NUMBER_ID in .env.',
      });
    }

    // Atomic slot reservation: guarantees max 1 retry even under concurrent requests
    const claimResult = db
      .prepare(
        `UPDATE message_sends
         SET retry_count = 1, status = 'pending', rendered_message = ?, parent_phone = ?, retry_approval_hash = '', updated_at = datetime('now')
         WHERE id = ? AND proctor_id = ? AND status = 'failed' AND retry_count = 0`
      )
      .run(renderedText, phoneCheck.normalized, sendId, req.proctor.id);

    if (claimResult.changes !== 1) {
      return res.status(409).json({ error: 'Retry was already executed or message is no longer failed.' });
    }

    if (config.dryRun) {
      db.transaction(() => {
        db.prepare(
          "UPDATE message_sends SET status = 'dry_run_sent', error_message = '', updated_at = datetime('now') WHERE id = ? AND proctor_id = ?"
        ).run(sendId, req.proctor.id);

        const nextBatchStatus = recomputeBatchStatus(db, sendRow.batch_id);
        db.prepare('UPDATE message_batches SET status = ? WHERE id = ? AND proctor_id = ?').run(
          nextBatchStatus,
          sendRow.batch_id,
          req.proctor.id
        );

        insertAudit.run(
          req.proctor.id,
          'MESSAGE_RETRY_DRY_RUN',
          JSON.stringify({
            sendId,
            batchId: sendRow.batch_id,
            rollNo: student.roll_no,
            phoneMasked: maskPhone(phoneCheck.normalized),
          })
        );
      })();
    } else {
      const sendOutcome = await sendWhatsAppTextMessage({
        token: config.whatsappToken,
        phoneNumberId: config.whatsappPhoneNumberId,
        apiVersion: config.whatsappApiVersion,
        to: phoneCheck.normalized,
        body: renderedText,
        fetchFn: whatsappOptions.fetchFn,
      });

      db.transaction(() => {
        if (sendOutcome.ok) {
          db.prepare(
            "UPDATE message_sends SET status = 'accepted', whatsapp_message_id = ?, error_message = '', updated_at = datetime('now') WHERE id = ? AND proctor_id = ?"
          ).run(sendOutcome.messageId, sendId, req.proctor.id);
        } else {
          db.prepare(
            "UPDATE message_sends SET status = 'failed', error_message = ?, updated_at = datetime('now') WHERE id = ? AND proctor_id = ?"
          ).run(sendOutcome.errorMessage, sendId, req.proctor.id);
        }

        const nextBatchStatus = recomputeBatchStatus(db, sendRow.batch_id);
        db.prepare('UPDATE message_batches SET status = ? WHERE id = ? AND proctor_id = ?').run(
          nextBatchStatus,
          sendRow.batch_id,
          req.proctor.id
        );

        insertAudit.run(
          req.proctor.id,
          'MESSAGE_RETRY_LIVE',
          JSON.stringify({
            sendId,
            batchId: sendRow.batch_id,
            rollNo: student.roll_no,
            ok: sendOutcome.ok,
            phoneMasked: maskPhone(phoneCheck.normalized),
          })
        );
      })();
    }

    const updatedSend = db
      .prepare(
        'SELECT id, batch_id, roll_no, parent_phone, rendered_message, whatsapp_message_id, status, error_message, retry_count, created_at, updated_at FROM message_sends WHERE id = ? AND proctor_id = ?'
      )
      .get(sendId, req.proctor.id);

    return res.json({
      ok: updatedSend.status !== 'failed',
      send: sanitizeSendRow(updatedSend),
    });
  });

  router.get('/batches', (req, res) => {
    const batches = db
      .prepare(
        'SELECT id, draft_id, title, status, dry_run, recipient_count, created_at FROM message_batches WHERE proctor_id = ? ORDER BY id DESC LIMIT 20'
      )
      .all(req.proctor.id);

    const selectSends = db.prepare(
      'SELECT id, roll_no, parent_phone, rendered_message, whatsapp_message_id, status, error_message, retry_count, created_at, updated_at FROM message_sends WHERE batch_id = ? AND proctor_id = ? ORDER BY roll_no ASC'
    );

    const enriched = batches.map((b) => ({
      ...b,
      dry_run: Boolean(b.dry_run),
      sends: selectSends.all(b.id, req.proctor.id).map(sanitizeSendRow),
    }));

    return res.json({ batches: enriched });
  });

  return router;
}
