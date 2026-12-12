import express from 'express';
import {
  WHITELISTED_PLACEHOLDERS,
  ensureIdentityPrefix,
  validateDraftTemplate,
  validatePollDraft,
  verifyTranslationPlaceholders,
} from '../lib/draftValidator.js';
import { getOwnedStudentsForProctor } from '../lib/agentTools.js';
import {
  runProctorAgent,
  translateDraftWithGemini,
} from '../lib/agentRunner.js';

const ALLOWED_FILTERS = new Set(['all', 'fee_due', 'low_attendance', 'course_pending', 'custom_rolls']);

function formatPollRow(row) {
  let options = [];
  try {
    options = JSON.parse(row.options_json || '[]');
  } catch {
    options = [];
  }
  return {
    ...row,
    options,
  };
}

export function createAgentRouter({ db, config, requireAuth, geminiLimiter, agentOptions = {} }) {
  const router = express.Router();
  router.use(requireAuth);

  const insertAudit = db.prepare(
    'INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)'
  );

  router.post('/agent/task', geminiLimiter, async (req, res) => {
    const task = typeof req.body?.task === 'string' ? req.body.task.trim() : '';
    if (!task) {
      return res.status(400).json({ error: 'Please describe the task for the proctor agent.' });
    }

    const result = await runProctorAgent({
      db,
      proctor: req.proctor,
      task,
      model: config.geminiModel,
      ...agentOptions,
    });

    insertAudit.run(
      req.proctor.id,
      'AGENT_TASK_RUN',
      JSON.stringify({
        status: result.status,
        toolCalls: (result.toolCalls || []).map((t) => t.name),
        createdDrafts: (result.createdDrafts || []).length,
        createdPolls: (result.createdPolls || []).length,
      })
    );

    if (!result.ok && result.status !== 'completed') {
      return res.status(result.status === 'unconfigured' ? 503 : 502).json({
        error: result.error,
        status: result.status,
      });
    }

    return res.json(result);
  });

  router.get('/drafts', (req, res) => {
    const messages = db
      .prepare(
        `SELECT id, title, template_text, status, recipient_filter, target_rolls_json,
                translated_language, translated_text, content_hash, created_at, updated_at
         FROM message_drafts
         WHERE proctor_id = ?
         ORDER BY id DESC`
      )
      .all(req.proctor.id);

    const polls = db
      .prepare(
        `SELECT id, question, options_json, status, recipient_filter, created_at, closed_at
         FROM polls
         WHERE proctor_id = ?
         ORDER BY id DESC`
      )
      .all(req.proctor.id)
      .map(formatPollRow);

    return res.json({
      whitelistedPlaceholders: WHITELISTED_PLACEHOLDERS,
      messages,
      polls,
    });
  });

  router.post('/drafts/messages', (req, res) => {
    const title = typeof req.body?.title === 'string' ? req.body.title.trim().slice(0, 120) : '';
    const rawTemplate = typeof req.body?.templateText === 'string' ? req.body.templateText.trim() : '';
    const recipientFilter = ALLOWED_FILTERS.has(req.body?.recipientFilter)
      ? req.body.recipientFilter
      : 'all';

    if (title.length < 2) {
      return res.status(400).json({ error: 'Draft title must be at least 2 characters.' });
    }

    const { students } = getOwnedStudentsForProctor(db, req.proctor.id);
    const check = validateDraftTemplate(rawTemplate, students);
    if (!check.valid) {
      return res.status(400).json({ error: check.reason });
    }

    const finalTemplate = ensureIdentityPrefix(rawTemplate, req.proctor);

    const createTx = db.transaction(() => {
      const result = db
        .prepare(
          `INSERT INTO message_drafts (proctor_id, title, template_text, status, recipient_filter)
           VALUES (?, ?, ?, 'draft', ?)`
        )
        .run(req.proctor.id, title, finalTemplate, recipientFilter);
      const draftId = Number(result.lastInsertRowid);
      insertAudit.run(
        req.proctor.id,
        'MESSAGE_DRAFT_CREATED',
        JSON.stringify({ draftId, source: 'manual', recipientFilter })
      );
      return draftId;
    });

    const draftId = createTx();
    const draft = db
      .prepare('SELECT * FROM message_drafts WHERE id = ? AND proctor_id = ?')
      .get(draftId, req.proctor.id);

    return res.status(201).json({ draft });
  });

  router.put('/drafts/messages/:id', (req, res) => {
    const draftId = Number(req.params.id);
    if (!Number.isInteger(draftId) || draftId <= 0) {
      return res.status(400).json({ error: 'Invalid draft ID.' });
    }

    const existing = db
      .prepare('SELECT * FROM message_drafts WHERE id = ? AND proctor_id = ?')
      .get(draftId, req.proctor.id);
    if (!existing) {
      return res.status(404).json({ error: 'Message draft not found.' });
    }
    if (existing.status === 'sent' || existing.status === 'cancelled') {
      return res.status(400).json({ error: `Cannot edit a ${existing.status} draft.` });
    }

    const title = typeof req.body?.title === 'string' ? req.body.title.trim().slice(0, 120) : existing.title;
    const rawTemplate =
      typeof req.body?.templateText === 'string' ? req.body.templateText.trim() : existing.template_text;
    const recipientFilter = ALLOWED_FILTERS.has(req.body?.recipientFilter)
      ? req.body.recipientFilter
      : existing.recipient_filter;

    const { students } = getOwnedStudentsForProctor(db, req.proctor.id);
    const check = validateDraftTemplate(rawTemplate, students);
    if (!check.valid) {
      return res.status(400).json({ error: check.reason });
    }

    const finalTemplate = ensureIdentityPrefix(rawTemplate, req.proctor);

    let translatedLanguage = existing.translated_language || '';
    let translatedText = existing.translated_text || '';

    if (typeof req.body?.translatedText === 'string') {
      const nextTrans = req.body.translatedText.trim();
      if (!nextTrans) {
        translatedLanguage = '';
        translatedText = '';
      } else {
        const transCheck = verifyTranslationPlaceholders(finalTemplate, nextTrans);
        if (!transCheck.valid) {
          return res.status(400).json({ error: transCheck.reason });
        }
        const transPiiCheck = validateDraftTemplate(nextTrans, students);
        if (!transPiiCheck.valid) {
          return res.status(400).json({ error: transPiiCheck.reason });
        }
        translatedText = nextTrans;
        translatedLanguage = req.body?.translatedLanguage || translatedLanguage || 'Custom';
      }
    } else if (finalTemplate !== existing.template_text) {
      // Template changed; invalidate old translation & old approval hash.
      translatedLanguage = '';
      translatedText = '';
    }

    const updateTx = db.transaction(() => {
      db.prepare(
        `UPDATE message_drafts
         SET title = ?, template_text = ?, recipient_filter = ?,
             translated_language = ?, translated_text = ?,
             status = 'draft', content_hash = '', updated_at = datetime('now')
         WHERE id = ? AND proctor_id = ?`
      ).run(
        title,
        finalTemplate,
        recipientFilter,
        translatedLanguage,
        translatedText,
        draftId,
        req.proctor.id
      );

      insertAudit.run(
        req.proctor.id,
        'MESSAGE_DRAFT_UPDATED',
        JSON.stringify({ draftId, recipientFilter })
      );
    });

    updateTx();
    const updated = db
      .prepare('SELECT * FROM message_drafts WHERE id = ? AND proctor_id = ?')
      .get(draftId, req.proctor.id);
    return res.json({ draft: updated });
  });

  router.post('/drafts/messages/:id/translate', geminiLimiter, async (req, res) => {
    const draftId = Number(req.params.id);
    if (!Number.isInteger(draftId) || draftId <= 0) {
      return res.status(400).json({ error: 'Invalid draft ID.' });
    }

    const existing = db
      .prepare('SELECT * FROM message_drafts WHERE id = ? AND proctor_id = ?')
      .get(draftId, req.proctor.id);
    if (!existing) {
      return res.status(404).json({ error: 'Message draft not found.' });
    }

    const targetLanguage = req.body?.targetLanguage;
    const { students } = getOwnedStudentsForProctor(db, req.proctor.id);

    const result = await translateDraftWithGemini({
      templateText: existing.template_text,
      targetLanguage,
      ownedStudents: students,
      model: config.geminiModel,
      ...(agentOptions.translateOptions || {}),
    });

    if (!result.ok) {
      return res.status(400).json({ error: result.error });
    }

    db.prepare(
      `UPDATE message_drafts
       SET translated_language = ?, translated_text = ?, status = 'draft', content_hash = '', updated_at = datetime('now')
       WHERE id = ? AND proctor_id = ?`
    ).run(result.targetLanguage, result.translatedText, draftId, req.proctor.id);

    insertAudit.run(
      req.proctor.id,
      'MESSAGE_DRAFT_TRANSLATED',
      JSON.stringify({ draftId, targetLanguage: result.targetLanguage })
    );

    const updated = db
      .prepare('SELECT * FROM message_drafts WHERE id = ? AND proctor_id = ?')
      .get(draftId, req.proctor.id);

    return res.json({ draft: updated });
  });

  router.delete('/drafts/messages/:id', (req, res) => {
    const draftId = Number(req.params.id);
    if (!Number.isInteger(draftId) || draftId <= 0) {
      return res.status(400).json({ error: 'Invalid draft ID.' });
    }

    const existing = db
      .prepare('SELECT id FROM message_drafts WHERE id = ? AND proctor_id = ?')
      .get(draftId, req.proctor.id);
    if (!existing) {
      return res.status(404).json({ error: 'Message draft not found.' });
    }

    db.prepare('DELETE FROM message_drafts WHERE id = ? AND proctor_id = ?').run(
      draftId,
      req.proctor.id
    );
    return res.json({ ok: true });
  });

  router.post('/drafts/polls', (req, res) => {
    const pollCheck = validatePollDraft({
      question: req.body?.question,
      options: req.body?.options,
    });
    if (!pollCheck.valid) {
      return res.status(400).json({ error: pollCheck.reason });
    }

    const recipientFilter =
      ALLOWED_FILTERS.has(req.body?.recipientFilter) && req.body?.recipientFilter !== 'custom_rolls'
        ? req.body.recipientFilter
        : 'all';

    const createTx = db.transaction(() => {
      const result = db
        .prepare(
          `INSERT INTO polls (proctor_id, question, options_json, status, recipient_filter)
           VALUES (?, ?, ?, 'draft', ?)`
        )
        .run(req.proctor.id, pollCheck.question, JSON.stringify(pollCheck.options), recipientFilter);
      const pollId = Number(result.lastInsertRowid);
      insertAudit.run(
        req.proctor.id,
        'POLL_DRAFT_CREATED',
        JSON.stringify({ pollId, source: 'manual', optionCount: pollCheck.options.length })
      );
      return pollId;
    });

    const pollId = createTx();
    const poll = db
      .prepare('SELECT * FROM polls WHERE id = ? AND proctor_id = ?')
      .get(pollId, req.proctor.id);
    return res.status(201).json({ poll: formatPollRow(poll) });
  });

  router.put('/drafts/polls/:id', (req, res) => {
    const pollId = Number(req.params.id);
    if (!Number.isInteger(pollId) || pollId <= 0) {
      return res.status(400).json({ error: 'Invalid poll ID.' });
    }

    const existing = db
      .prepare('SELECT * FROM polls WHERE id = ? AND proctor_id = ?')
      .get(pollId, req.proctor.id);
    if (!existing) {
      return res.status(404).json({ error: 'Poll draft not found.' });
    }
    if (existing.status !== 'draft') {
      return res.status(400).json({ error: `Cannot edit a ${existing.status} poll.` });
    }

    const pollCheck = validatePollDraft({
      question: req.body?.question ?? existing.question,
      options: req.body?.options ?? JSON.parse(existing.options_json || '[]'),
    });
    if (!pollCheck.valid) {
      return res.status(400).json({ error: pollCheck.reason });
    }

    const recipientFilter =
      ALLOWED_FILTERS.has(req.body?.recipientFilter) && req.body?.recipientFilter !== 'custom_rolls'
        ? req.body.recipientFilter
        : existing.recipient_filter;

    const updateTx = db.transaction(() => {
      db.prepare(
        `UPDATE polls SET question = ?, options_json = ?, recipient_filter = ?
         WHERE id = ? AND proctor_id = ?`
      ).run(
        pollCheck.question,
        JSON.stringify(pollCheck.options),
        recipientFilter,
        pollId,
        req.proctor.id
      );
      insertAudit.run(
        req.proctor.id,
        'POLL_DRAFT_UPDATED',
        JSON.stringify({ pollId, optionCount: pollCheck.options.length })
      );
    });

    updateTx();
    const updated = db
      .prepare('SELECT * FROM polls WHERE id = ? AND proctor_id = ?')
      .get(pollId, req.proctor.id);
    return res.json({ poll: formatPollRow(updated) });
  });

  router.delete('/drafts/polls/:id', (req, res) => {
    const pollId = Number(req.params.id);
    if (!Number.isInteger(pollId) || pollId <= 0) {
      return res.status(400).json({ error: 'Invalid poll ID.' });
    }

    const existing = db
      .prepare('SELECT id FROM polls WHERE id = ? AND proctor_id = ?')
      .get(pollId, req.proctor.id);
    if (!existing) {
      return res.status(404).json({ error: 'Poll draft not found.' });
    }

    db.prepare('DELETE FROM polls WHERE id = ? AND proctor_id = ?').run(pollId, req.proctor.id);
    return res.json({ ok: true });
  });

  return router;
}
