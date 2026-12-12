import express from 'express';
import { getOwnedStudentsForProctor } from '../lib/agentTools.js';
import { ensureIdentityPrefix } from '../lib/draftValidator.js';
import { isRollOwnedByRanges } from '../lib/rollNumbers.js';
import { validateParentPhone } from '../lib/phone.js';
import { maskPhone } from '../lib/mask.js';
import { sendWhatsAppInteractivePoll } from '../lib/whatsapp.js';
import {
  computeApprovalHash,
  computeDataFingerprint,
  filterStudentsForDraft,
  scanBatchForLeaks,
} from '../lib/messageRenderer.js';
import {
  recordInteractivePollReply,
  recordUnmatchedPollReply,
} from '../lib/pollReplies.js';

function parseOptions(optionsJson) {
  try {
    const parsed = JSON.parse(optionsJson || '[]');
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

function sanitizeCsvCell(value) {
  let str = String(value ?? '');
  if (/^[=+\-@\t\r]/.test(str)) {
    str = `'${str}`;
  }
  if (/[",\n\r]/.test(str)) {
    return `"${str.replace(/"/g, '""')}"`;
  }
  return str;
}

export function createPollsRouter({ db, config, requireAuth, whatsappOptions = {} }) {
  const router = express.Router();
  router.use(requireAuth);

  const insertAudit = db.prepare(
    'INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)'
  );

  router.post('/:id/preview', (req, res) => {
    const pollId = Number(req.params.id);
    if (!Number.isInteger(pollId) || pollId <= 0) {
      return res.status(400).json({ error: 'Valid poll ID is required.' });
    }

    const poll = db
      .prepare('SELECT * FROM polls WHERE id = ? AND proctor_id = ?')
      .get(pollId, req.proctor.id);
    if (!poll) {
      return res.status(404).json({ error: 'Poll not found.' });
    }
    if (poll.status === 'cancelled') {
      return res.status(400).json({ error: 'This poll was cancelled due to a roll range change.' });
    }
    if (poll.status !== 'draft') {
      return res.status(400).json({ error: `Poll #${pollId} has already been ${poll.status}.` });
    }

    const options = parseOptions(poll.options_json);
    const renderedQuestion = ensureIdentityPrefix(poll.question, req.proctor);
    const pollBodySignature = `${renderedQuestion} | ${options.join(' / ')}`;

    const { students } = getOwnedStudentsForProctor(db, req.proctor.id);
    const matching = filterStudentsForDraft(students, poll);

    const recipients = [];
    for (const student of matching) {
      const phoneCheck = validateParentPhone(student.parent_phone);
      let eligible = true;
      let blockReason = null;

      if (student.opted_out) {
        eligible = false;
        blockReason = 'Parent opted out (STOP)';
      } else if (!student.consent_confirmed_at) {
        eligible = false;
        blockReason = 'Parent consent not confirmed';
      } else if (!phoneCheck.valid) {
        eligible = false;
        blockReason = phoneCheck.reason;
      }

      recipients.push({
        studentId: student.id,
        rollNo: student.roll_no,
        studentName: student.name,
        parentName: student.parent_name,
        parentPhone: phoneCheck.valid ? phoneCheck.normalized : student.parent_phone || '',
        eligible,
        blockReason,
      });
    }

    const eligibleItems = recipients
      .filter((r) => r.eligible)
      .map((r) => ({
        rollNo: r.rollNo,
        parentPhone: r.parentPhone,
        renderedText: pollBodySignature,
      }));

    return res.json({
      poll: {
        id: poll.id,
        question: poll.question,
        renderedQuestion,
        options,
        status: poll.status,
        recipient_filter: poll.recipient_filter,
      },
      interactiveType: options.length <= 3 ? 'button' : 'list',
      dryRun: config.dryRun,
      promptQuestion: 'Can I send this poll?',
      recipients,
      eligibleCount: eligibleItems.length,
      blockedCount: recipients.length - eligibleItems.length,
      contentHash: computeApprovalHash(eligibleItems),
      dataFingerprint: computeDataFingerprint(matching),
    });
  });

  router.post('/:id/approve', (req, res) => {
    const pollId = Number(req.params.id);
    const items = Array.isArray(req.body?.recipients) ? req.body.recipients : [];
    if (!Number.isInteger(pollId) || pollId <= 0) {
      return res.status(400).json({ error: 'Valid poll ID is required.' });
    }

    const poll = db
      .prepare('SELECT * FROM polls WHERE id = ? AND proctor_id = ?')
      .get(pollId, req.proctor.id);
    if (!poll) {
      return res.status(404).json({ error: 'Poll not found.' });
    }
    if (poll.status !== 'draft') {
      return res.status(400).json({ error: `Cannot approve a ${poll.status} poll.` });
    }
    if (items.length === 0) {
      return res.status(400).json({ error: 'Select at least one recipient to approve.' });
    }

    const options = parseOptions(poll.options_json);
    const renderedQuestion = ensureIdentityPrefix(poll.question, req.proctor);
    const pollBodySignature = `${renderedQuestion} | ${options.join(' / ')}`;

    const { ranges, students } = getOwnedStudentsForProctor(db, req.proctor.id);
    const studentByRoll = new Map(students.map((s) => [s.roll_no, s]));
    const matching = filterStudentsForDraft(students, poll);

    const validatedItems = [];
    const seen = new Set();
    for (const item of items) {
      const ownership = isRollOwnedByRanges(item?.rollNo, ranges);
      if (!ownership.valid || !ownership.owned) {
        return res.status(403).json({ error: `Roll ${item?.rollNo} is outside your allotted ranges.` });
      }
      if (seen.has(ownership.normalized)) {
        return res.status(400).json({ error: `Duplicate recipient ${ownership.normalized}.` });
      }
      seen.add(ownership.normalized);

      const student = studentByRoll.get(ownership.normalized);
      if (!student) {
        return res.status(400).json({ error: `Student ${ownership.normalized} not found.` });
      }
      if (student.opted_out) {
        return res.status(400).json({ error: `Parent of ${student.roll_no} has opted out.` });
      }
      if (!student.consent_confirmed_at) {
        return res.status(400).json({ error: `Consent missing for ${student.roll_no}.` });
      }
      const phoneCheck = validateParentPhone(student.parent_phone);
      if (!phoneCheck.valid) {
        return res.status(400).json({ error: `Invalid phone for ${student.roll_no}.` });
      }

      validatedItems.push({
        rollNo: student.roll_no,
        parentPhone: phoneCheck.normalized,
        renderedText: pollBodySignature,
      });
    }

    const contentHash = computeApprovalHash(validatedItems);
    const dataFingerprint = computeDataFingerprint(matching);

    db.prepare('UPDATE polls SET content_hash = ? WHERE id = ? AND proctor_id = ?').run(
      contentHash,
      pollId,
      req.proctor.id
    );

    return res.json({
      contentHash,
      dataFingerprint,
      approvedCount: validatedItems.length,
    });
  });

  router.post('/:id/send', async (req, res) => {
    const pollId = Number(req.params.id);
    const submittedHash = String(req.body?.contentHash || '').trim();
    const submittedFingerprint = String(req.body?.dataFingerprint || '').trim();
    const items = Array.isArray(req.body?.recipients) ? req.body.recipients : [];

    if (!Number.isInteger(pollId) || pollId <= 0 || !submittedHash || !submittedFingerprint) {
      return res.status(400).json({ error: 'Preview and approval are required before sending a poll.' });
    }
    if (items.length === 0) {
      return res.status(400).json({ error: 'At least one eligible recipient is required.' });
    }

    const poll = db
      .prepare('SELECT * FROM polls WHERE id = ? AND proctor_id = ?')
      .get(pollId, req.proctor.id);
    if (!poll) {
      return res.status(404).json({ error: 'Poll not found.' });
    }
    if (poll.status === 'cancelled') {
      return res.status(400).json({ error: 'This poll was cancelled due to a roll range change.' });
    }

    const options = parseOptions(poll.options_json);
    const renderedQuestion = ensureIdentityPrefix(poll.question, req.proctor);
    const pollBodySignature = `${renderedQuestion} | ${options.join(' / ')}`;

    // Idempotency check if already sent with same approval hash
    if ((poll.status === 'sent' || poll.status === 'closed') && poll.content_hash === submittedHash) {
      const existingRecipients = db
        .prepare(
          'SELECT id, roll_no, parent_phone, send_status, whatsapp_message_id, error_message FROM poll_recipients WHERE poll_id = ? AND proctor_id = ? ORDER BY roll_no ASC'
        )
        .all(pollId, req.proctor.id)
        .map(({ parent_phone, ...rest }) => ({
          ...rest,
          parent_phone_masked: maskPhone(parent_phone),
        }));

      return res.json({
        ok: true,
        deduplicated: true,
        pollId,
        recipients: existingRecipients,
      });
    }

    if (poll.status !== 'draft') {
      return res.status(400).json({ error: `Poll #${pollId} is already ${poll.status}.` });
    }

    const { ranges, students } = getOwnedStudentsForProctor(db, req.proctor.id);
    const studentByRoll = new Map(students.map((s) => [s.roll_no, s]));
    const matching = filterStudentsForDraft(students, poll);

    const currentFingerprint = computeDataFingerprint(matching);
    if (currentFingerprint !== submittedFingerprint) {
      return res.status(409).json({
        error: 'Student data changed after poll preview. Refresh preview and approve again.',
        requiresReapproval: true,
      });
    }

    const finalItems = [];
    const seen = new Set();
    for (const item of items) {
      const ownership = isRollOwnedByRanges(item?.rollNo, ranges);
      if (!ownership.valid || !ownership.owned) {
        return res.status(403).json({ error: `Roll ${item?.rollNo} is outside your allotted ranges.` });
      }
      if (seen.has(ownership.normalized)) {
        return res.status(400).json({ error: `Duplicate recipient ${ownership.normalized}.` });
      }
      seen.add(ownership.normalized);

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

      finalItems.push({
        studentId: student.id,
        rollNo: student.roll_no,
        parentPhone: phoneCheck.normalized,
        renderedText: pollBodySignature,
      });
    }

    const recomputedHash = computeApprovalHash(finalItems);
    if (recomputedHash !== submittedHash) {
      return res.status(409).json({
        error: 'Poll recipients changed after preview. Approve updated preview before sending.',
        requiresReapproval: true,
      });
    }

    // Post-render leak scanner on poll text against all students
    const externalStudents = db
      .prepare('SELECT roll_no, name, parent_phone FROM students WHERE proctor_id != ?')
      .all(req.proctor.id);
    const leakResult = scanBatchForLeaks(finalItems, students, req.proctor, externalStudents);
    if (!leakResult.clean) {
      insertAudit.run(
        req.proctor.id,
        'LEAK_SCANNER_BLOCKED',
        JSON.stringify({
          pollId,
          leakCount: leakResult.leaks.length,
          affectedRolls: leakResult.leaks.map((l) => l.targetRollNo),
        })
      );
      return res.status(422).json({
        error: 'Leak scanner blocked this poll because the text contained another student\'s details.',
        leaks: leakResult.leaks,
      });
    }

    if (config.dryRun) {
      db.transaction(() => {
        const insertRec = db.prepare(
          `INSERT INTO poll_recipients (
            poll_id, proctor_id, student_id, roll_no, parent_phone, idempotency_key, send_status
          ) VALUES (?, ?, ?, ?, ?, ?, 'dry_run_sent')`
        );

        for (const item of finalItems) {
          const idempotencyKey = `poll:${pollId}:proctor:${req.proctor.id}:hash:${recomputedHash}:roll:${item.rollNo}`;
          insertRec.run(
            pollId,
            req.proctor.id,
            item.studentId,
            item.rollNo,
            item.parentPhone,
            idempotencyKey
          );
        }

        db.prepare(
          "UPDATE polls SET status = 'sent', dry_run = 1, content_hash = ? WHERE id = ? AND proctor_id = ?"
        ).run(recomputedHash, pollId, req.proctor.id);

        insertAudit.run(
          req.proctor.id,
          'POLL_SENT_DRY_RUN',
          JSON.stringify({
            pollId,
            recipientCount: finalItems.length,
            interactiveType: options.length <= 3 ? 'button' : 'list',
          })
        );
      })();

      const created = db
        .prepare(
          'SELECT id, roll_no, parent_phone, send_status, whatsapp_message_id, error_message FROM poll_recipients WHERE poll_id = ? AND proctor_id = ? ORDER BY roll_no ASC'
        )
        .all(pollId, req.proctor.id)
        .map(({ parent_phone, ...rest }) => ({
          ...rest,
          parent_phone_masked: maskPhone(parent_phone),
        }));

      return res.status(201).json({
        ok: true,
        deduplicated: false,
        pollId,
        dryRun: true,
        recipients: created,
      });
    }

    if (!config.whatsappToken || !config.whatsappPhoneNumberId) {
      return res.status(503).json({
        error: 'Live WhatsApp sending requires WHATSAPP_TOKEN and WHATSAPP_PHONE_NUMBER_ID in .env.',
      });
    }

    // Reserve poll_recipients atomically before outbound calls
    const reserved = db.transaction(() => {
      const insertRec = db.prepare(
        `INSERT INTO poll_recipients (
          poll_id, proctor_id, student_id, roll_no, parent_phone, idempotency_key, send_status
        ) VALUES (?, ?, ?, ?, ?, ?, 'pending')`
      );
      const rows = [];
      for (const item of finalItems) {
        const idempotencyKey = `poll:${pollId}:proctor:${req.proctor.id}:hash:${recomputedHash}:roll:${item.rollNo}`;
        const r = insertRec.run(
          pollId,
          req.proctor.id,
          item.studentId,
          item.rollNo,
          item.parentPhone,
          idempotencyKey
        );
        rows.push({
          pollRecipientId: Number(r.lastInsertRowid),
          ...item,
        });
      }
      db.prepare(
        "UPDATE polls SET status = 'sent', dry_run = 0, content_hash = ? WHERE id = ? AND proctor_id = ?"
      ).run(recomputedHash, pollId, req.proctor.id);
      return rows;
    })();

    const markAccepted = db.prepare(
      "UPDATE poll_recipients SET send_status = 'accepted', whatsapp_message_id = ?, error_message = '', updated_at = datetime('now') WHERE id = ? AND proctor_id = ?"
    );
    const markFailed = db.prepare(
      "UPDATE poll_recipients SET send_status = 'failed', error_message = ?, updated_at = datetime('now') WHERE id = ? AND proctor_id = ?"
    );

    let acceptedCount = 0;
    let failedCount = 0;

    for (const row of reserved) {
      const freshOwned = getOwnedStudentsForProctor(db, req.proctor.id);
      const freshStudent = freshOwned.students.find((s) => s.roll_no === row.rollNo);
      const freshPhone = freshStudent ? validateParentPhone(freshStudent.parent_phone) : { valid: false };

      if (!freshStudent || freshStudent.opted_out || !freshStudent.consent_confirmed_at || !freshPhone.valid) {
        markFailed.run('Blocked during pre-send recheck.', row.pollRecipientId, req.proctor.id);
        failedCount += 1;
        continue;
      }

      const outcome = await sendWhatsAppInteractivePoll({
        token: config.whatsappToken,
        phoneNumberId: config.whatsappPhoneNumberId,
        apiVersion: config.whatsappApiVersion,
        to: freshPhone.normalized,
        pollRecipientId: row.pollRecipientId,
        bodyText: renderedQuestion,
        options,
        fetchFn: whatsappOptions.fetchFn,
      });

      if (outcome.ok) {
        markAccepted.run(outcome.messageId, row.pollRecipientId, req.proctor.id);
        acceptedCount += 1;
      } else {
        markFailed.run(outcome.errorMessage, row.pollRecipientId, req.proctor.id);
        failedCount += 1;
      }
    }

    insertAudit.run(
      req.proctor.id,
      'POLL_SENT_LIVE',
      JSON.stringify({
        pollId,
        acceptedCount,
        failedCount,
        interactiveType: options.length <= 3 ? 'button' : 'list',
      })
    );

    const created = db
      .prepare(
        'SELECT id, roll_no, parent_phone, send_status, whatsapp_message_id, error_message FROM poll_recipients WHERE poll_id = ? AND proctor_id = ? ORDER BY roll_no ASC'
      )
      .all(pollId, req.proctor.id)
      .map(({ parent_phone, ...rest }) => ({
        ...rest,
        parent_phone_masked: maskPhone(parent_phone),
      }));

    return res.status(201).json({
      ok: true,
      deduplicated: false,
      pollId,
      dryRun: false,
      recipients: created,
    });
  });

  router.post('/:id/close', (req, res) => {
    const pollId = Number(req.params.id);
    if (!Number.isInteger(pollId) || pollId <= 0) {
      return res.status(400).json({ error: 'Valid poll ID is required.' });
    }

    const poll = db
      .prepare('SELECT * FROM polls WHERE id = ? AND proctor_id = ?')
      .get(pollId, req.proctor.id);
    if (!poll) {
      return res.status(404).json({ error: 'Poll not found.' });
    }
    if (poll.status !== 'sent' && poll.status !== 'closed') {
      return res.status(400).json({ error: 'Only sent polls can be closed.' });
    }

    if (poll.status === 'sent') {
      db.transaction(() => {
        db.prepare(
          "UPDATE polls SET status = 'closed', closed_at = datetime('now') WHERE id = ? AND proctor_id = ?"
        ).run(pollId, req.proctor.id);

        insertAudit.run(req.proctor.id, 'POLL_CLOSED', JSON.stringify({ pollId }));
      })();
    }

    const updated = db
      .prepare('SELECT * FROM polls WHERE id = ? AND proctor_id = ?')
      .get(pollId, req.proctor.id);

    return res.json({
      ok: true,
      poll: {
        ...updated,
        options: parseOptions(updated.options_json),
      },
    });
  });

  router.get('/:id/results', (req, res) => {
    const pollId = Number(req.params.id);
    if (!Number.isInteger(pollId) || pollId <= 0) {
      return res.status(400).json({ error: 'Valid poll ID is required.' });
    }

    const poll = db
      .prepare('SELECT * FROM polls WHERE id = ? AND proctor_id = ?')
      .get(pollId, req.proctor.id);
    if (!poll) {
      return res.status(404).json({ error: 'Poll not found.' });
    }

    const options = parseOptions(poll.options_json);
    const rows = db
      .prepare(
        `SELECT pr.*, s.name AS student_name, s.parent_name AS parent_name
         FROM poll_recipients pr
         LEFT JOIN students s ON s.id = pr.student_id AND s.proctor_id = pr.proctor_id
         WHERE pr.poll_id = ? AND pr.proctor_id = ?
         ORDER BY pr.roll_no ASC`
      )
      .all(pollId, req.proctor.id);

    const optionCounts = options.map((label, index) => ({
      index,
      label,
      totalCount: 0,
      onTimeCount: 0,
      lateCount: 0,
    }));

    let respondedCount = 0;
    let lateCount = 0;
    let failedCount = 0;

    const recipients = rows.map((r) => {
      let answerHistory = [];
      try {
        answerHistory = JSON.parse(r.answer_history_json || '[]');
      } catch {
        answerHistory = [];
      }

      if (r.send_status === 'failed') failedCount += 1;

      if (r.latest_answer_index !== null && r.latest_answer_index !== undefined) {
        respondedCount += 1;
        if (r.late_after_close) lateCount += 1;
        const tally = optionCounts[r.latest_answer_index];
        if (tally) {
          tally.totalCount += 1;
          if (r.late_after_close) tally.lateCount += 1;
          else tally.onTimeCount += 1;
        }
      }

      return {
        id: r.id,
        roll_no: r.roll_no,
        student_name: r.student_name || '',
        parent_name: r.parent_name || '',
        parent_phone_masked: maskPhone(r.parent_phone),
        send_status: r.send_status,
        error_message: r.error_message,
        latest_answer_index: r.latest_answer_index,
        latest_answer_text: r.latest_answer_text,
        answered_at: r.answered_at,
        late_after_close: Boolean(r.late_after_close),
        answer_history: answerHistory,
      };
    });

    const unmatchedReplies = db
      .prepare(
        `SELECT id, roll_no, parent_phone, reply_text, created_at
         FROM poll_unmatched_replies
         WHERE poll_id = ? AND proctor_id = ?
         ORDER BY id DESC`
      )
      .all(pollId, req.proctor.id)
      .map(({ parent_phone, ...rest }) => ({
        ...rest,
        parent_phone_masked: maskPhone(parent_phone),
      }));

    return res.json({
      poll: {
        id: poll.id,
        question: poll.question,
        options,
        status: poll.status,
        dry_run: Boolean(poll.dry_run),
        created_at: poll.created_at,
        closed_at: poll.closed_at,
      },
      summary: {
        totalSent: rows.length,
        respondedCount,
        pendingCount: Math.max(0, rows.length - respondedCount - failedCount),
        lateCount,
        failedCount,
      },
      optionCounts,
      recipients,
      unmatchedReplies,
    });
  });

  router.get('/:id/export.csv', (req, res) => {
    const pollId = Number(req.params.id);
    if (!Number.isInteger(pollId) || pollId <= 0) {
      return res.status(400).json({ error: 'Valid poll ID is required.' });
    }

    const poll = db
      .prepare('SELECT id, question, status FROM polls WHERE id = ? AND proctor_id = ?')
      .get(pollId, req.proctor.id);
    if (!poll) {
      return res.status(404).json({ error: 'Poll not found.' });
    }

    const rows = db
      .prepare(
        `SELECT pr.*, s.name AS student_name, s.parent_name AS parent_name
         FROM poll_recipients pr
         LEFT JOIN students s ON s.id = pr.student_id AND s.proctor_id = pr.proctor_id
         WHERE pr.poll_id = ? AND pr.proctor_id = ?
         ORDER BY pr.roll_no ASC`
      )
      .all(pollId, req.proctor.id);

    const header = [
      'Roll No',
      'Student Name',
      'Parent Name',
      'Masked Phone',
      'Send Status',
      'Latest Answer',
      'Answered At',
      'Late After Close',
      'Answer History Count',
    ];

    const lines = [header.map(sanitizeCsvCell).join(',')];
    for (const r of rows) {
      let histLen = 0;
      try {
        const parsed = JSON.parse(r.answer_history_json || '[]');
        histLen = Array.isArray(parsed) ? parsed.length : 0;
      } catch {
        histLen = 0;
      }

      lines.push(
        [
          r.roll_no,
          r.student_name || '',
          r.parent_name || '',
          maskPhone(r.parent_phone),
          r.send_status,
          r.latest_answer_text || '',
          r.answered_at || '',
          r.late_after_close ? 'Yes' : 'No',
          String(histLen),
        ]
          .map(sanitizeCsvCell)
          .join(',')
      );
    }

    res.setHeader('Content-Type', 'text/csv; charset=utf-8');
    res.setHeader('Content-Disposition', `attachment; filename="poll-${pollId}-results.csv"`);
    return res.send(lines.join('\n'));
  });

  // DRY_RUN simulation control for testing poll responses, history overwrites, late flags, and unmatched text
  router.post('/:id/simulate-reply', (req, res) => {
    if (!config.dryRun) {
      return res.status(400).json({
        error: 'Simulate parent reply is only available when DRY_RUN=true.',
      });
    }

    const pollId = Number(req.params.id);
    const rollNo = String(req.body?.rollNo || '').trim().toUpperCase();
    if (!Number.isInteger(pollId) || pollId <= 0 || !rollNo) {
      return res.status(400).json({ error: 'Valid pollId and rollNo are required.' });
    }

    const poll = db
      .prepare('SELECT * FROM polls WHERE id = ? AND proctor_id = ?')
      .get(pollId, req.proctor.id);
    if (!poll) {
      return res.status(404).json({ error: 'Poll not found.' });
    }
    if (poll.status !== 'sent' && poll.status !== 'closed') {
      return res.status(400).json({ error: 'Send the poll before simulating a parent reply.' });
    }

    const recipient = db
      .prepare('SELECT * FROM poll_recipients WHERE poll_id = ? AND proctor_id = ? AND roll_no = ?')
      .get(pollId, req.proctor.id, rollNo);
    if (!recipient) {
      return res.status(404).json({ error: `Roll ${rollNo} was not a recipient of this poll.` });
    }

    if (req.body?.optionIndex !== undefined && req.body?.optionIndex !== null && req.body?.optionIndex !== '') {
      const optionIndex = Number(req.body.optionIndex);
      const result = db.transaction(() =>
        recordInteractivePollReply({
          db,
          pollRecipientId: recipient.id,
          optionIndex,
          source: 'dry_run_simulation',
        })
      )();

      if (!result.ok) {
        return res.status(400).json({ error: `Could not record reply: ${result.reason}` });
      }
      return res.json({ ok: true, type: 'interactive', ...result });
    }

    const freeText = typeof req.body?.freeText === 'string' ? req.body.freeText.trim() : '';
    if (!freeText) {
      return res.status(400).json({ error: 'Provide either optionIndex or freeText.' });
    }

    db.transaction(() => {
      recordUnmatchedPollReply({
        db,
        proctorId: req.proctor.id,
        pollId: poll.id,
        studentId: recipient.student_id,
        rollNo: recipient.roll_no,
        parentPhone: recipient.parent_phone,
        replyText: freeText,
      });
    })();

    return res.json({ ok: true, type: 'unmatched', rollNo: recipient.roll_no });
  });

  return router;
}
