import { maskPhone } from './mask.js';

export function recordInteractivePollReply({
  db,
  pollRecipientId,
  optionIndex,
  senderPhone = null,
  source = 'whatsapp_webhook',
}) {
  const recipient = db
    .prepare('SELECT * FROM poll_recipients WHERE id = ?')
    .get(pollRecipientId);
  if (!recipient) {
    return { ok: false, reason: 'recipient_not_found' };
  }

  if (senderPhone && recipient.parent_phone !== senderPhone) {
    return { ok: false, reason: 'sender_phone_mismatch' };
  }

  const poll = db.prepare('SELECT * FROM polls WHERE id = ?').get(recipient.poll_id);
  if (!poll || poll.status === 'cancelled') {
    return { ok: false, reason: 'poll_unavailable' };
  }

  let options = [];
  try {
    options = JSON.parse(poll.options_json || '[]');
  } catch {
    options = [];
  }

  if (!Number.isInteger(optionIndex) || optionIndex < 0 || optionIndex >= options.length) {
    return { ok: false, reason: 'invalid_option_index' };
  }

  const optionText = String(options[optionIndex]);
  const isLate = poll.status === 'closed';
  const answeredAt = new Date().toISOString().replace('T', ' ').slice(0, 19);

  let history = [];
  try {
    const parsed = JSON.parse(recipient.answer_history_json || '[]');
    if (Array.isArray(parsed)) history = parsed;
  } catch {
    history = [];
  }

  history.push({
    optionIndex,
    optionText,
    answeredAt,
    late: isLate,
    source,
  });

  db.prepare(
    `UPDATE poll_recipients
     SET latest_answer_index = ?,
         latest_answer_text = ?,
         answered_at = ?,
         late_after_close = ?,
         answer_history_json = ?,
         updated_at = datetime('now')
     WHERE id = ? AND proctor_id = ?`
  ).run(
    optionIndex,
    optionText,
    answeredAt,
    isLate ? 1 : 0,
    JSON.stringify(history),
    recipient.id,
    recipient.proctor_id
  );

  db.prepare(
    'INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)'
  ).run(
    recipient.proctor_id,
    'POLL_REPLY_RECORDED',
    JSON.stringify({
      pollId: poll.id,
      rollNo: recipient.roll_no,
      optionIndex,
      optionText,
      late: isLate,
      source,
      phoneMasked: maskPhone(recipient.parent_phone),
    })
  );

  return {
    ok: true,
    pollId: poll.id,
    rollNo: recipient.roll_no,
    optionText,
    late: isLate,
    historyLength: history.length,
  };
}

export function recordUnmatchedPollReply({
  db,
  proctorId,
  pollId = null,
  studentId = null,
  rollNo = '',
  parentPhone,
  replyText,
  whatsappMessageId = '',
}) {
  const cleanText = String(replyText || '').trim().slice(0, 500);
  if (!cleanText) return { ok: false };

  db.prepare(
    `INSERT INTO poll_unmatched_replies (
      proctor_id, poll_id, student_id, roll_no, parent_phone, reply_text, whatsapp_message_id
    ) VALUES (?, ?, ?, ?, ?, ?, ?)`
  ).run(proctorId, pollId, studentId, rollNo, parentPhone, cleanText, whatsappMessageId);

  db.prepare(
    'INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)'
  ).run(
    proctorId,
    'POLL_UNMATCHED_REPLY',
    JSON.stringify({
      pollId,
      rollNo,
      phoneMasked: maskPhone(parentPhone),
      preview: cleanText.slice(0, 80),
    })
  );

  return { ok: true };
}
