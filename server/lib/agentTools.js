import { Type } from '@google/genai';
import { isRollOwnedByRanges } from './rollNumbers.js';
import {
  ensureIdentityPrefix,
  validateDraftTemplate,
  validatePollDraft,
} from './draftValidator.js';

// Locked-down tool schemas: NO proctor, range, or roll-prefix parameters exist.
export const AGENT_TOOL_DECLARATIONS = [
  {
    name: 'search_students',
    description:
      'Search the logged-in proctor allotted students by category or text query. Never returns phone numbers.',
    parameters: {
      type: Type.OBJECT,
      properties: {
        filterType: {
          type: Type.STRING,
          description:
            'Filter group: "all", "fee_due", "low_attendance", "course_pending", or "search".',
        },
        query: {
          type: Type.STRING,
          description: 'Optional student name or roll number filter when filterType is "search".',
        },
        attendanceThreshold: {
          type: Type.NUMBER,
          description: 'Optional numeric attendance threshold (default 75) when filterType is "low_attendance".',
        },
      },
      required: ['filterType'],
    },
  },
  {
    name: 'get_student_fields',
    description:
      'Retrieve specific academic fields (excluding phone numbers) for the logged-in proctor allotted students.',
    parameters: {
      type: Type.OBJECT,
      properties: {
        fields: {
          type: Type.ARRAY,
          items: { type: Type.STRING },
          description:
            'Allowed fields: roll_no, name, parent_name, mid1_marks, mid2_marks, semester_results, attendance, fee_due, course_reg_status.',
        },
      },
      required: ['fields'],
    },
  },
  {
    name: 'create_message_draft',
    description:
      'Save a message template draft using whitelisted placeholders. Does NOT send any message.',
    parameters: {
      type: Type.OBJECT,
      properties: {
        title: {
          type: Type.STRING,
          description: 'Short title describing the message draft.',
        },
        templateText: {
          type: Type.STRING,
          description:
            'Message template using ONLY whitelisted placeholders like {student_name}, {roll_no}, {mid2_marks}, {attendance}, {fee_due}. Never include literal student names, roll numbers, or phone numbers.',
        },
        recipientFilter: {
          type: Type.STRING,
          description:
            'Target recipient subset: "all", "fee_due", "low_attendance", "course_pending", or "custom_rolls".',
        },
        targetRolls: {
          type: Type.ARRAY,
          items: { type: Type.STRING },
          description: 'Optional roll numbers when recipientFilter is "custom_rolls".',
        },
      },
      required: ['title', 'templateText', 'recipientFilter'],
    },
  },
  {
    name: 'create_poll_draft',
    description:
      'Save a poll draft with a question and 2 to 10 short options (max 20 chars each). Does NOT send the poll.',
    parameters: {
      type: Type.OBJECT,
      properties: {
        question: {
          type: Type.STRING,
          description: 'Clear question for parents to answer.',
        },
        options: {
          type: Type.ARRAY,
          items: { type: Type.STRING },
          description: '2 to 10 answer options, each 20 characters or fewer.',
        },
        recipientFilter: {
          type: Type.STRING,
          description: 'Target recipient subset: "all", "fee_due", "low_attendance", or "course_pending".',
        },
      },
      required: ['question', 'options'],
    },
  },
];

const SAFE_READ_FIELDS = new Set([
  'roll_no',
  'name',
  'parent_name',
  'mid1_marks',
  'mid2_marks',
  'semester_results',
  'attendance',
  'fee_due',
  'course_reg_status',
]);

const ALLOWED_FILTERS = new Set(['all', 'fee_due', 'low_attendance', 'course_pending', 'custom_rolls']);

function parseAttendancePercent(raw) {
  const num = Number.parseFloat(String(raw || '').replace('%', '').trim());
  return Number.isFinite(num) ? num : null;
}

function parseFeeAmount(raw) {
  const num = Number.parseFloat(String(raw || '').replace(/[^0-9.-]/g, ''));
  return Number.isFinite(num) ? num : 0;
}

export function getOwnedStudentsForProctor(db, proctorId) {
  const ranges = db
    .prepare('SELECT id, prefix, start_serial, end_serial FROM roll_ranges WHERE proctor_id = ?')
    .all(proctorId);

  const rows = db
    .prepare(
      `SELECT id, roll_no, name, parent_name, parent_phone, consent_confirmed_at, opted_out,
              mid1_marks, mid2_marks, semester_results, attendance, fee_due, course_reg_status
       FROM students WHERE proctor_id = ? ORDER BY roll_no ASC`
    )
    .all(proctorId);

  return {
    ranges,
    students: rows.filter((r) => isRollOwnedByRanges(r.roll_no, ranges).owned),
  };
}

// Strip parent_phone completely so Gemini never sees any phone numbers.
function sanitizeStudentForModel(row) {
  return {
    roll_no: row.roll_no,
    name: row.name,
    parent_name: row.parent_name,
    hasParentPhone: Boolean(row.parent_phone),
    consentConfirmed: Boolean(row.consent_confirmed_at),
    optedOut: Boolean(row.opted_out),
    mid1_marks: row.mid1_marks,
    mid2_marks: row.mid2_marks,
    semester_results: row.semester_results,
    attendance: row.attendance,
    fee_due: row.fee_due,
    course_reg_status: row.course_reg_status,
  };
}

export function executeLockedAgentTool({ db, proctor, toolName, args }) {
  const { ranges, students } = getOwnedStudentsForProctor(db, proctor.id);

  if (toolName === 'search_students') {
    const filterType = String(args?.filterType || 'all');
    const query = String(args?.query || '').trim().toLowerCase();
    const threshold = Number.isFinite(Number(args?.attendanceThreshold))
      ? Number(args.attendanceThreshold)
      : 75;

    let matched = students;
    if (filterType === 'fee_due') {
      matched = students.filter((s) => parseFeeAmount(s.fee_due) > 0);
    } else if (filterType === 'low_attendance') {
      matched = students.filter((s) => {
        const pct = parseAttendancePercent(s.attendance);
        return pct !== null && pct < threshold;
      });
    } else if (filterType === 'course_pending') {
      matched = students.filter((s) =>
        String(s.course_reg_status || '').toLowerCase().includes('pending')
      );
    } else if (filterType === 'search' && query) {
      matched = students.filter(
        (s) =>
          s.roll_no.toLowerCase().includes(query) ||
          s.name.toLowerCase().includes(query) ||
          s.parent_name.toLowerCase().includes(query)
      );
    }

    return {
      ok: true,
      count: matched.length,
      students: matched.map(sanitizeStudentForModel),
    };
  }

  if (toolName === 'get_student_fields') {
    const requested = Array.isArray(args?.fields)
      ? args.fields.filter((f) => SAFE_READ_FIELDS.has(f))
      : ['roll_no', 'name'];
    const fieldsToUse = requested.length > 0 ? requested : ['roll_no', 'name'];

    return {
      ok: true,
      count: students.length,
      students: students.map((row) => {
        const entry = {
          roll_no: row.roll_no,
          hasParentPhone: Boolean(row.parent_phone),
          optedOut: Boolean(row.opted_out),
        };
        for (const f of fieldsToUse) {
          entry[f] = row[f];
        }
        return entry;
      }),
    };
  }

  if (toolName === 'create_message_draft') {
    const title = String(args?.title || 'Parent Update').trim().slice(0, 120) || 'Parent Update';
    const rawTemplate = String(args?.templateText || '').trim();
    const validation = validateDraftTemplate(rawTemplate, students);
    if (!validation.valid) {
      return { ok: false, error: validation.reason };
    }

    const recipientFilter = ALLOWED_FILTERS.has(args?.recipientFilter)
      ? args.recipientFilter
      : 'all';

    let targetRolls = [];
    if (recipientFilter === 'custom_rolls' && Array.isArray(args?.targetRolls)) {
      targetRolls = args.targetRolls
        .map((r) => isRollOwnedByRanges(String(r), ranges))
        .filter((res) => res.valid && res.owned)
        .map((res) => res.normalized);
    }

    const finalTemplate = ensureIdentityPrefix(rawTemplate, proctor);

    const insertTx = db.transaction(() => {
      const result = db
        .prepare(
          `INSERT INTO message_drafts (proctor_id, title, template_text, status, recipient_filter, target_rolls_json)
           VALUES (?, ?, ?, 'draft', ?, ?)`
        )
        .run(proctor.id, title, finalTemplate, recipientFilter, JSON.stringify(targetRolls));

      const draftId = Number(result.lastInsertRowid);
      db.prepare('INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)').run(
        proctor.id,
        'MESSAGE_DRAFT_CREATED',
        JSON.stringify({ draftId, source: 'agent', recipientFilter })
      );
      return draftId;
    });

    const draftId = insertTx();
    const draft = db.prepare('SELECT * FROM message_drafts WHERE id = ? AND proctor_id = ?').get(draftId, proctor.id);
    return { ok: true, draft };
  }

  if (toolName === 'create_poll_draft') {
    const pollCheck = validatePollDraft({
      question: args?.question,
      options: args?.options,
    });
    if (!pollCheck.valid) {
      return { ok: false, error: pollCheck.reason };
    }

    const recipientFilter = ALLOWED_FILTERS.has(args?.recipientFilter) && args.recipientFilter !== 'custom_rolls'
      ? args.recipientFilter
      : 'all';

    const insertTx = db.transaction(() => {
      const result = db
        .prepare(
          `INSERT INTO polls (proctor_id, question, options_json, status, recipient_filter)
           VALUES (?, ?, ?, 'draft', ?)`
        )
        .run(proctor.id, pollCheck.question, JSON.stringify(pollCheck.options), recipientFilter);

      const pollId = Number(result.lastInsertRowid);
      db.prepare('INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)').run(
        proctor.id,
        'POLL_DRAFT_CREATED',
        JSON.stringify({ pollId, source: 'agent', optionCount: pollCheck.options.length })
      );
      return pollId;
    });

    const pollId = insertTx();
    const poll = db.prepare('SELECT * FROM polls WHERE id = ? AND proctor_id = ?').get(pollId, proctor.id);
    return {
      ok: true,
      poll: {
        ...poll,
        options: JSON.parse(poll.options_json),
      },
    };
  }

  return { ok: false, error: `Tool "${toolName}" is not permitted.` };
}
