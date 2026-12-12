import express from 'express';
import {
  formatRollNumber,
  isRollOwnedByRanges,
  parseRollRange,
  rangesOverlap,
} from '../lib/rollNumbers.js';
import { maskPhone } from '../lib/mask.js';

function decorateRange(row) {
  return {
    id: row.id,
    prefix: row.prefix,
    start_serial: row.start_serial,
    end_serial: row.end_serial,
    start_roll: formatRollNumber(row.prefix, row.start_serial),
    end_roll: formatRollNumber(row.prefix, row.end_serial),
    capacity: row.end_serial - row.start_serial + 1,
    created_at: row.created_at,
  };
}

export function createProctorRouter({ db, requireAuth }) {
  const router = express.Router();
  router.use(requireAuth);

  const selectRanges = db.prepare(
    'SELECT id, proctor_id, prefix, start_serial, end_serial, created_at FROM roll_ranges WHERE proctor_id = ? ORDER BY prefix ASC, start_serial ASC'
  );
  const selectRangeById = db.prepare(
    'SELECT id, proctor_id, prefix, start_serial, end_serial, created_at FROM roll_ranges WHERE id = ? AND proctor_id = ?'
  );
  const cancelDraftsStmt = db.prepare(
    "UPDATE message_drafts SET status = 'cancelled', updated_at = datetime('now') WHERE proctor_id = ? AND status IN ('draft', 'approved')"
  );
  const cancelPollsStmt = db.prepare(
    "UPDATE polls SET status = 'cancelled' WHERE proctor_id = ? AND status = 'draft'"
  );
  const insertAudit = db.prepare(
    'INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)'
  );

  function cancelUnsentForProctor(proctorId) {
    const draftsResult = cancelDraftsStmt.run(proctorId);
    const pollsResult = cancelPollsStmt.run(proctorId);
    return {
      cancelledDrafts: draftsResult.changes,
      cancelledPolls: pollsResult.changes,
    };
  }

  router.put('/department', (req, res) => {
    const department = typeof req.body?.department === 'string' ? req.body.department.trim() : '';
    if (department.length < 2 || department.length > 80) {
      return res.status(400).json({ error: 'Department must be between 2 and 80 characters.' });
    }

    const updateTx = db.transaction(() => {
      db.prepare('UPDATE proctors SET department = ? WHERE id = ?').run(department, req.proctor.id);
      insertAudit.run(
        req.proctor.id,
        'DEPARTMENT_UPDATED',
        JSON.stringify({ department })
      );
    });

    updateTx();
    const updated = db
      .prepare('SELECT id, name, email, department, created_at FROM proctors WHERE id = ?')
      .get(req.proctor.id);

    return res.json({ proctor: updated });
  });

  router.get('/ranges', (req, res) => {
    const rows = selectRanges.all(req.proctor.id);
    const unsentDraftsCount = db
      .prepare("SELECT COUNT(*) AS count FROM message_drafts WHERE proctor_id = ? AND status IN ('draft', 'approved')")
      .get(req.proctor.id).count;
    const unsentPollsCount = db
      .prepare("SELECT COUNT(*) AS count FROM polls WHERE proctor_id = ? AND status = 'draft'")
      .get(req.proctor.id).count;

    return res.json({
      ranges: rows.map(decorateRange),
      unsentDraftsCount,
      unsentPollsCount,
    });
  });

  router.post('/ranges', (req, res) => {
    const parsed = parseRollRange(req.body?.startRoll, req.body?.endRoll);
    if (!parsed.valid) {
      return res.status(400).json({ error: parsed.error });
    }

    const existing = selectRanges.all(req.proctor.id);
    const overlap = rangesOverlap(parsed, existing);
    if (overlap) {
      return res.status(409).json({
        error: `Overlaps existing range ${formatRollNumber(overlap.prefix, overlap.start_serial)}–${formatRollNumber(overlap.prefix, overlap.end_serial)}.`,
      });
    }

    const txResult = db.transaction(() => {
      db.prepare(
        'INSERT INTO roll_ranges (proctor_id, prefix, start_serial, end_serial) VALUES (?, ?, ?, ?)'
      ).run(req.proctor.id, parsed.prefix, parsed.startSerial, parsed.endSerial);

      const cancelled = cancelUnsentForProctor(req.proctor.id);

      insertAudit.run(
        req.proctor.id,
        'ROLL_RANGE_ADDED',
        JSON.stringify({
          range: `${parsed.startRoll}-${parsed.endRoll}`,
          cancelledDrafts: cancelled.cancelledDrafts,
          cancelledPolls: cancelled.cancelledPolls,
        })
      );

      return cancelled;
    })();

    const updated = selectRanges.all(req.proctor.id).map(decorateRange);
    return res.status(201).json({
      ranges: updated,
      ...txResult,
    });
  });

  router.put('/ranges/:id', (req, res) => {
    const rangeId = Number(req.params.id);
    if (!Number.isInteger(rangeId) || rangeId <= 0) {
      return res.status(400).json({ error: 'Invalid range ID.' });
    }

    const current = selectRangeById.get(rangeId, req.proctor.id);
    if (!current) {
      return res.status(404).json({ error: 'Roll range not found.' });
    }

    const parsed = parseRollRange(req.body?.startRoll, req.body?.endRoll);
    if (!parsed.valid) {
      return res.status(400).json({ error: parsed.error });
    }

    const others = selectRanges.all(req.proctor.id).filter((r) => r.id !== rangeId);
    const overlap = rangesOverlap(parsed, others);
    if (overlap) {
      return res.status(409).json({
        error: `Overlaps existing range ${formatRollNumber(overlap.prefix, overlap.start_serial)}–${formatRollNumber(overlap.prefix, overlap.end_serial)}.`,
      });
    }

    const txResult = db.transaction(() => {
      db.prepare(
        'UPDATE roll_ranges SET prefix = ?, start_serial = ?, end_serial = ? WHERE id = ? AND proctor_id = ?'
      ).run(parsed.prefix, parsed.startSerial, parsed.endSerial, rangeId, req.proctor.id);

      const cancelled = cancelUnsentForProctor(req.proctor.id);

      insertAudit.run(
        req.proctor.id,
        'ROLL_RANGE_UPDATED',
        JSON.stringify({
          rangeId,
          previous: `${formatRollNumber(current.prefix, current.start_serial)}-${formatRollNumber(current.prefix, current.end_serial)}`,
          updated: `${parsed.startRoll}-${parsed.endRoll}`,
          cancelledDrafts: cancelled.cancelledDrafts,
          cancelledPolls: cancelled.cancelledPolls,
        })
      );

      return cancelled;
    })();

    const updated = selectRanges.all(req.proctor.id).map(decorateRange);
    return res.json({
      ranges: updated,
      ...txResult,
    });
  });

  router.delete('/ranges/:id', (req, res) => {
    const rangeId = Number(req.params.id);
    if (!Number.isInteger(rangeId) || rangeId <= 0) {
      return res.status(400).json({ error: 'Invalid range ID.' });
    }

    const current = selectRangeById.get(rangeId, req.proctor.id);
    if (!current) {
      return res.status(404).json({ error: 'Roll range not found.' });
    }

    const txResult = db.transaction(() => {
      db.prepare('DELETE FROM roll_ranges WHERE id = ? AND proctor_id = ?').run(
        rangeId,
        req.proctor.id
      );

      const cancelled = cancelUnsentForProctor(req.proctor.id);

      insertAudit.run(
        req.proctor.id,
        'ROLL_RANGE_DELETED',
        JSON.stringify({
          rangeId,
          removed: `${formatRollNumber(current.prefix, current.start_serial)}-${formatRollNumber(current.prefix, current.end_serial)}`,
          cancelledDrafts: cancelled.cancelledDrafts,
          cancelledPolls: cancelled.cancelledPolls,
        })
      );

      return cancelled;
    })();

    const updated = selectRanges.all(req.proctor.id).map(decorateRange);
    return res.json({
      ranges: updated,
      ...txResult,
    });
  });

  router.post('/check-roll', (req, res) => {
    const rawRoll = req.body?.rollNo;
    const ranges = selectRanges.all(req.proctor.id);
    const result = isRollOwnedByRanges(rawRoll, ranges);

    return res.json({
      valid: result.valid,
      owned: result.owned,
      normalized: result.normalized,
      prefix: result.prefix || null,
      serial: result.serial || null,
      reason: result.reason,
      matchedRange: result.matchedRange ? decorateRange(result.matchedRange) : null,
    });
  });

  router.get('/students', (req, res) => {
    const ranges = selectRanges.all(req.proctor.id);
    const rows = db
      .prepare(
        `SELECT id, roll_no, name, parent_name, parent_phone, consent_confirmed_at, opted_out,
                mid1_marks, mid2_marks, semester_results, attendance, fee_due, course_reg_status, updated_at
         FROM students
         WHERE proctor_id = ?
         ORDER BY roll_no ASC`
      )
      .all(req.proctor.id);

    const ownedStudents = [];
    let outOfRangeCount = 0;

    for (const row of rows) {
      const ownership = isRollOwnedByRanges(row.roll_no, ranges);
      if (ownership.owned) {
        ownedStudents.push({
          id: row.id,
          roll_no: row.roll_no,
          name: row.name,
          parent_name: row.parent_name,
          parent_phone_masked: maskPhone(row.parent_phone),
          consent_confirmed_at: row.consent_confirmed_at,
          opted_out: Boolean(row.opted_out),
          mid1_marks: row.mid1_marks,
          mid2_marks: row.mid2_marks,
          semester_results: row.semester_results,
          attendance: row.attendance,
          fee_due: row.fee_due,
          course_reg_status: row.course_reg_status,
          updated_at: row.updated_at,
        });
      } else {
        outOfRangeCount += 1;
      }
    }

    return res.json({
      students: ownedStudents,
      outOfRangeCount,
    });
  });

  router.post('/students', async (req, res) => {
    const { validateParentPhone } = await import('../lib/phone.js');
    const ranges = selectRanges.all(req.proctor.id);
    if (ranges.length === 0) {
      return res.status(400).json({ error: 'Add at least one roll range before adding students.' });
    }

    const ownership = isRollOwnedByRanges(req.body?.rollNo, ranges);
    if (!ownership.valid) {
      return res.status(400).json({ error: ownership.reason });
    }
    if (!ownership.owned) {
      return res.status(403).json({ error: 'Roll number is outside your allotted ranges.' });
    }

    const name = typeof req.body?.name === 'string' ? req.body.name.trim().slice(0, 120) : '';
    if (name.length < 2) {
      return res.status(400).json({ error: 'Student name must be at least 2 characters.' });
    }

    const parentName = typeof req.body?.parentName === 'string' ? req.body.parentName.trim().slice(0, 120) : '';
    const rawPhone = typeof req.body?.parentPhone === 'string' ? req.body.parentPhone.trim() : '';
    const consentConfirmed = Boolean(req.body?.consentConfirmed);

    let normalizedPhone = '';
    if (rawPhone) {
      const phoneCheck = validateParentPhone(rawPhone);
      if (!phoneCheck.valid) {
        return res.status(400).json({ error: phoneCheck.reason });
      }
      if (!consentConfirmed) {
        return res.status(400).json({
          error: 'Confirm that the parent agreed to receive messages before saving a phone number.',
        });
      }
      normalizedPhone = phoneCheck.normalized;
    }

    const cleanField = (val, max = 80) => (typeof val === 'string' ? val.trim().slice(0, max) : '');
    const mid1 = cleanField(req.body?.mid1Marks);
    const mid2 = cleanField(req.body?.mid2Marks);
    const semResults = cleanField(req.body?.semesterResults);
    const attendance = cleanField(req.body?.attendance);
    const feeDue = cleanField(req.body?.feeDue);
    const courseReg = cleanField(req.body?.courseRegStatus);

    const saveTx = db.transaction(() => {
      const existing = db
        .prepare('SELECT id, consent_confirmed_at FROM students WHERE proctor_id = ? AND roll_no = ?')
        .get(req.proctor.id, ownership.normalized);

      const consentTimestamp = normalizedPhone
        ? new Date().toISOString().replace('T', ' ').slice(0, 19)
        : existing?.consent_confirmed_at || null;

      db.prepare(`
        INSERT INTO students (
          proctor_id, roll_no, name, parent_name, parent_phone, consent_confirmed_at,
          mid1_marks, mid2_marks, semester_results, attendance, fee_due, course_reg_status, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
        ON CONFLICT(proctor_id, roll_no) DO UPDATE SET
          name = excluded.name,
          parent_name = CASE WHEN excluded.parent_name != '' THEN excluded.parent_name ELSE students.parent_name END,
          parent_phone = CASE WHEN excluded.parent_phone != '' THEN excluded.parent_phone ELSE students.parent_phone END,
          consent_confirmed_at = COALESCE(excluded.consent_confirmed_at, students.consent_confirmed_at),
          mid1_marks = CASE WHEN excluded.mid1_marks != '' THEN excluded.mid1_marks ELSE students.mid1_marks END,
          mid2_marks = CASE WHEN excluded.mid2_marks != '' THEN excluded.mid2_marks ELSE students.mid2_marks END,
          semester_results = CASE WHEN excluded.semester_results != '' THEN excluded.semester_results ELSE students.semester_results END,
          attendance = CASE WHEN excluded.attendance != '' THEN excluded.attendance ELSE students.attendance END,
          fee_due = CASE WHEN excluded.fee_due != '' THEN excluded.fee_due ELSE students.fee_due END,
          course_reg_status = CASE WHEN excluded.course_reg_status != '' THEN excluded.course_reg_status ELSE students.course_reg_status END,
          updated_at = datetime('now')
      `).run(
        req.proctor.id,
        ownership.normalized,
        name,
        parentName,
        normalizedPhone,
        consentTimestamp,
        mid1,
        mid2,
        semResults,
        attendance,
        feeDue,
        courseReg
      );

      insertAudit.run(
        req.proctor.id,
        'STUDENT_SAVED_MANUAL',
        JSON.stringify({
          rollNo: ownership.normalized,
          mode: existing ? 'updated' : 'created',
          phoneMasked: normalizedPhone ? maskPhone(normalizedPhone) : null,
        })
      );
    });

    saveTx();
    return res.status(201).json({ ok: true, rollNo: ownership.normalized });
  });

  router.post('/students/:rollNo/opt-out', (req, res) => {
    const ranges = selectRanges.all(req.proctor.id);
    const ownership = isRollOwnedByRanges(req.params.rollNo, ranges);
    if (!ownership.valid || !ownership.owned) {
      return res.status(404).json({ error: 'Student not found in your allotted ranges.' });
    }

    const existing = db
      .prepare('SELECT id, roll_no, parent_phone, opted_out FROM students WHERE proctor_id = ? AND roll_no = ?')
      .get(req.proctor.id, ownership.normalized);
    if (!existing) {
      return res.status(404).json({ error: 'Student not found.' });
    }

    const optedOut = req.body?.optedOut ? 1 : 0;

    db.transaction(() => {
      db.prepare(
        "UPDATE students SET opted_out = ?, updated_at = datetime('now') WHERE id = ? AND proctor_id = ?"
      ).run(optedOut, existing.id, req.proctor.id);

      insertAudit.run(
        req.proctor.id,
        'PARENT_OPT_OUT_UPDATED',
        JSON.stringify({
          rollNo: existing.roll_no,
          optedOut: Boolean(optedOut),
          phoneMasked: maskPhone(existing.parent_phone),
        })
      );
    })();

    return res.json({
      ok: true,
      rollNo: existing.roll_no,
      optedOut: Boolean(optedOut),
    });
  });

  router.get('/audit-logs', (req, res) => {
    const rows = db
      .prepare(
        'SELECT id, action, details_json, created_at FROM audit_logs WHERE proctor_id = ? ORDER BY id DESC LIMIT 50'
      )
      .all(req.proctor.id);

    return res.json({
      logs: rows.map((row) => {
        let details = {};
        try {
          details = JSON.parse(row.details_json || '{}');
        } catch {
          details = {};
        }
        return {
          id: row.id,
          action: row.action,
          details,
          created_at: row.created_at,
        };
      }),
    });
  });

  return router;
}
