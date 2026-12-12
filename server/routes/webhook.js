import express from 'express';
import { maskPhone } from '../lib/mask.js';
import {
  classifyWhatsAppError,
  normalizeWebhookPhone,
  verifyWebhookSignature,
  verifyWebhookTokenMatch,
} from '../lib/whatsapp.js';
import {
  recordInteractivePollReply,
  recordUnmatchedPollReply,
} from '../lib/pollReplies.js';

const STATUS_RANK = {
  pending: 0,
  accepted: 1,
  sent: 2,
  delivered: 3,
  read: 4,
};

const STOP_KEYWORDS = new Set(['STOP', 'STOPALL', 'UNSUBSCRIBE', 'CANCEL', 'OPTOUT', 'OPT OUT']);
const POLL_REPLY_ID_REGEX = /^poll:(\d+):(\d+)$/;

function extractInteractiveReplyId(msg) {
  if (typeof msg?.interactive?.button_reply?.id === 'string') {
    return msg.interactive.button_reply.id.trim();
  }
  if (typeof msg?.interactive?.list_reply?.id === 'string') {
    return msg.interactive.list_reply.id.trim();
  }
  return '';
}

function extractIncomingText(msg) {
  if (typeof msg?.text?.body === 'string') return msg.text.body.trim();
  if (typeof msg?.button?.text === 'string') return msg.button.text.trim();
  if (typeof msg?.interactive?.button_reply?.title === 'string') {
    return msg.interactive.button_reply.title.trim();
  }
  if (typeof msg?.interactive?.list_reply?.title === 'string') {
    return msg.interactive.list_reply.title.trim();
  }
  return '';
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

export function createWebhookRouter({ db, config, webhookLimiter }) {
  const router = express.Router();
  if (webhookLimiter) {
    router.use(webhookLimiter);
  }

  const insertEvent = db.prepare(
    'INSERT OR IGNORE INTO webhook_events (event_key, event_type) VALUES (?, ?)'
  );
  const insertAudit = db.prepare(
    'INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)'
  );

  // Meta webhook handshake verification
  router.get('/', (req, res) => {
    const mode = req.query?.['hub.mode'];
    const token = req.query?.['hub.verify_token'];
    const challenge = req.query?.['hub.challenge'];

    if (
      mode === 'subscribe' &&
      verifyWebhookTokenMatch(token, config.whatsappVerifyToken) &&
      typeof challenge === 'string'
    ) {
      return res.status(200).type('text/plain').send(challenge);
    }

    return res.status(403).json({ error: 'Webhook verification failed.' });
  });

  // Meta webhook event handler (HMAC-SHA256 verified against raw body)
  router.post('/', (req, res) => {
    const signature = req.headers['x-hub-signature-256'];
    const isValidSig = verifyWebhookSignature({
      rawBody: req.rawBody,
      signatureHeader: signature,
      appSecret: config.whatsappAppSecret,
    });

    if (!isValidSig) {
      return res.status(401).json({ error: 'Invalid webhook signature.' });
    }

    const entries = Array.isArray(req.body?.entry) ? req.body.entry : [];
    let statusesProcessed = 0;
    let optOutsProcessed = 0;
    let pollRepliesProcessed = 0;
    let unmatchedRepliesProcessed = 0;

    const processTx = db.transaction(() => {
      for (const entry of entries) {
        const changes = Array.isArray(entry?.changes) ? entry.changes : [];
        for (const change of changes) {
          const value = change?.value || {};

          // 1. Delivery statuses (for both message_sends and poll_recipients)
          const statuses = Array.isArray(value.statuses) ? value.statuses : [];
          for (const st of statuses) {
            const wamid = String(st?.id || '').trim();
            const nextStatus = String(st?.status || '').trim().toLowerCase();
            if (!wamid || (!Object.hasOwn(STATUS_RANK, nextStatus) && nextStatus !== 'failed')) {
              continue;
            }

            const eventRes = insertEvent.run(`status:${wamid}:${nextStatus}`, 'status');
            if (eventRes.changes === 0) {
              continue; // Duplicate webhook delivery
            }

            const sendRow = db
              .prepare(
                'SELECT id, batch_id, proctor_id, roll_no, parent_phone, status FROM message_sends WHERE whatsapp_message_id = ?'
              )
              .get(wamid);

            if (sendRow) {
              if (nextStatus === 'failed') {
                const firstErr = Array.isArray(st?.errors) ? st.errors[0] : null;
                const classified = classifyWhatsAppError(firstErr);
                if (sendRow.status !== 'read') {
                  db.prepare(
                    "UPDATE message_sends SET status = 'failed', error_message = ?, updated_at = datetime('now') WHERE id = ?"
                  ).run(classified.errorMessage, sendRow.id);
                }
              } else {
                const curRank = STATUS_RANK[sendRow.status] ?? -1;
                const nextRank = STATUS_RANK[nextStatus];
                if (nextRank > curRank) {
                  db.prepare(
                    "UPDATE message_sends SET status = ?, error_message = '', updated_at = datetime('now') WHERE id = ?"
                  ).run(nextStatus, sendRow.id);
                }
              }

              const nextBatchStatus = recomputeBatchStatus(db, sendRow.batch_id);
              db.prepare('UPDATE message_batches SET status = ? WHERE id = ?').run(
                nextBatchStatus,
                sendRow.batch_id
              );

              insertAudit.run(
                sendRow.proctor_id,
                'WHATSAPP_STATUS_UPDATED',
                JSON.stringify({
                  batchId: sendRow.batch_id,
                  sendId: sendRow.id,
                  rollNo: sendRow.roll_no,
                  status: nextStatus,
                  phoneMasked: maskPhone(sendRow.parent_phone),
                })
              );
              statusesProcessed += 1;
              continue;
            }

            const pollRec = db
              .prepare(
                'SELECT id, poll_id, proctor_id, roll_no, parent_phone, send_status FROM poll_recipients WHERE whatsapp_message_id = ?'
              )
              .get(wamid);

            if (pollRec) {
              if (nextStatus === 'failed') {
                const firstErr = Array.isArray(st?.errors) ? st.errors[0] : null;
                const classified = classifyWhatsAppError(firstErr);
                if (pollRec.send_status !== 'read') {
                  db.prepare(
                    "UPDATE poll_recipients SET send_status = 'failed', error_message = ?, updated_at = datetime('now') WHERE id = ?"
                  ).run(classified.errorMessage, pollRec.id);
                }
              } else {
                const curRank = STATUS_RANK[pollRec.send_status] ?? -1;
                const nextRank = STATUS_RANK[nextStatus];
                if (nextRank > curRank) {
                  db.prepare(
                    "UPDATE poll_recipients SET send_status = ?, error_message = '', updated_at = datetime('now') WHERE id = ?"
                  ).run(nextStatus, pollRec.id);
                }
              }
              statusesProcessed += 1;
            }
          }

          // 2. Incoming messages (STOP opt-outs, interactive poll replies, unmatched free-text replies)
          const messages = Array.isArray(value.messages) ? value.messages : [];
          for (const msg of messages) {
            const msgId = String(msg?.id || '').trim();
            if (msgId) {
              const eventRes = insertEvent.run(`msg:${msgId}`, 'message');
              if (eventRes.changes === 0) continue; // Duplicate webhook delivery
            }

            const senderPhone = normalizeWebhookPhone(msg?.from);
            const text = extractIncomingText(msg);
            const normalizedText = text.replace(/\s+/g, ' ').trim().toUpperCase();

            // 2A. STOP keyword auto-opt-out
            if (senderPhone && STOP_KEYWORDS.has(normalizedText)) {
              const matchingStudents = db
                .prepare(
                  'SELECT id, proctor_id, roll_no, opted_out FROM students WHERE parent_phone = ?'
                )
                .all(senderPhone);

              if (matchingStudents.length > 0) {
                db.prepare(
                  "UPDATE students SET opted_out = 1, updated_at = datetime('now') WHERE parent_phone = ?"
                ).run(senderPhone);

                const rollsByProctor = new Map();
                for (const s of matchingStudents) {
                  if (!rollsByProctor.has(s.proctor_id)) {
                    rollsByProctor.set(s.proctor_id, []);
                  }
                  rollsByProctor.get(s.proctor_id).push(s.roll_no);
                }

                for (const [proctorId, rolls] of rollsByProctor.entries()) {
                  insertAudit.run(
                    proctorId,
                    'PARENT_OPT_OUT_VIA_WHATSAPP',
                    JSON.stringify({
                      keyword: normalizedText,
                      rollNos: rolls,
                      phoneMasked: maskPhone(senderPhone),
                    })
                  );
                }
                optOutsProcessed += matchingStudents.length;
              }
              continue;
            }

            // 2B. Interactive poll button/list reply: poll:<poll_recipient_id>:<option_index>
            const interactiveId = extractInteractiveReplyId(msg);
            const pollMatch = POLL_REPLY_ID_REGEX.exec(interactiveId);
            if (pollMatch) {
              const pollRecipientId = Number(pollMatch[1]);
              const optionIndex = Number(pollMatch[2]);
              const recOutcome = recordInteractivePollReply({
                db,
                pollRecipientId,
                optionIndex,
                senderPhone,
                source: 'whatsapp_webhook',
              });
              if (recOutcome.ok) {
                pollRepliesProcessed += 1;
              }
              continue;
            }

            // 2C. Unmatched free-text reply (map strictly to matching proctor & poll recipient)
            if (senderPhone && text) {
              const contextWamid = String(msg?.context?.id || '').trim();
              let targetRec = null;

              if (contextWamid) {
                targetRec = db
                  .prepare(
                    'SELECT id, proctor_id, poll_id, student_id, roll_no, parent_phone FROM poll_recipients WHERE whatsapp_message_id = ?'
                  )
                  .get(contextWamid);
              }

              if (!targetRec) {
                targetRec = db
                  .prepare(
                    `SELECT pr.id, pr.proctor_id, pr.poll_id, pr.student_id, pr.roll_no, pr.parent_phone
                     FROM poll_recipients pr
                     JOIN polls p ON p.id = pr.poll_id
                     WHERE pr.parent_phone = ? AND p.status IN ('sent', 'closed')
                     ORDER BY CASE WHEN p.status = 'sent' THEN 0 ELSE 1 END, pr.id DESC
                     LIMIT 1`
                  )
                  .get(senderPhone);
              }

              if (targetRec) {
                recordUnmatchedPollReply({
                  db,
                  proctorId: targetRec.proctor_id,
                  pollId: targetRec.poll_id,
                  studentId: targetRec.student_id,
                  rollNo: targetRec.roll_no,
                  parentPhone: targetRec.parent_phone,
                  replyText: text,
                  whatsappMessageId: msgId,
                });
                unmatchedRepliesProcessed += 1;
              }
            }
          }
        }
      }
    });

    processTx();

    return res.status(200).json({
      ok: true,
      statusesProcessed,
      optOutsProcessed,
      pollRepliesProcessed,
      unmatchedRepliesProcessed,
    });
  });

  return router;
}
