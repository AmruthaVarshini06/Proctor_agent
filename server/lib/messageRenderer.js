import crypto from 'node:crypto';
import { ensureIdentityPrefix, extractPlaceholders } from './draftValidator.js';
import { validateParentPhone } from './phone.js';

function parseAttendancePercent(raw) {
  const num = Number.parseFloat(String(raw || '').replace('%', '').trim());
  return Number.isFinite(num) ? num : null;
}

function parseFeeAmount(raw) {
  const num = Number.parseFloat(String(raw || '').replace(/[^0-9.-]/g, ''));
  return Number.isFinite(num) ? num : 0;
}

export function filterStudentsForDraft(ownedStudents, draft) {
  const filter = draft?.recipient_filter || 'all';
  if (filter === 'fee_due') {
    return ownedStudents.filter((s) => parseFeeAmount(s.fee_due) > 0);
  }
  if (filter === 'low_attendance') {
    return ownedStudents.filter((s) => {
      const pct = parseAttendancePercent(s.attendance);
      return pct !== null && pct < 75;
    });
  }
  if (filter === 'course_pending') {
    return ownedStudents.filter((s) =>
      String(s.course_reg_status || '').toLowerCase().includes('pending')
    );
  }
  if (filter === 'custom_rolls') {
    let targetSet = new Set();
    try {
      const parsed = JSON.parse(draft?.target_rolls_json || '[]');
      if (Array.isArray(parsed)) {
        targetSet = new Set(parsed.map((r) => String(r).trim().toUpperCase()));
      }
    } catch {
      targetSet = new Set();
    }
    return ownedStudents.filter((s) => targetSet.has(s.roll_no));
  }
  return ownedStudents;
}

export function renderStudentMessage(templateText, student, proctor) {
  const fullTemplate = ensureIdentityPrefix(templateText, proctor);
  const tokens = extractPlaceholders(fullTemplate);

  const fieldValues = {
    student_name: String(student.name || '').trim(),
    roll_no: String(student.roll_no || '').trim(),
    parent_name: String(student.parent_name || '').trim(),
    mid1_marks: String(student.mid1_marks || '').trim(),
    mid2_marks: String(student.mid2_marks || '').trim(),
    semester_results: String(student.semester_results || '').trim(),
    attendance: String(student.attendance || '').trim(),
    fee_due: String(student.fee_due || '').trim(),
    course_reg_status: String(student.course_reg_status || '').trim(),
  };

  const missingFields = [];
  for (const token of tokens) {
    if (!fieldValues[token]) {
      missingFields.push(token);
    }
  }

  if (missingFields.length > 0) {
    return {
      ok: false,
      missingFields: [...new Set(missingFields)],
      renderedText: '',
    };
  }

  const renderedText = fullTemplate.replace(/\{([^{}]+)\}/g, (_match, key) => fieldValues[key] ?? '');
  return {
    ok: true,
    missingFields: [],
    renderedText,
  };
}

export function computeDataFingerprint(students) {
  const normalized = [...students]
    .sort((a, b) => a.roll_no.localeCompare(b.roll_no))
    .map((s) => ({
      roll_no: s.roll_no,
      name: s.name,
      parent_name: s.parent_name,
      parent_phone: s.parent_phone,
      consent_confirmed_at: s.consent_confirmed_at,
      opted_out: Boolean(s.opted_out),
      mid1_marks: s.mid1_marks,
      mid2_marks: s.mid2_marks,
      semester_results: s.semester_results,
      attendance: s.attendance,
      fee_due: s.fee_due,
      course_reg_status: s.course_reg_status,
    }));

  return crypto.createHash('sha256').update(JSON.stringify(normalized)).digest('hex');
}

export function computeApprovalHash(items) {
  const canonical = [...items]
    .sort((a, b) => String(a.rollNo).localeCompare(String(b.rollNo)))
    .map((item) => ({
      rollNo: String(item.rollNo).trim().toUpperCase(),
      parentPhone: String(item.parentPhone || '').trim(),
      renderedText: String(item.renderedText || '').trim(),
    }));

  return crypto.createHash('sha256').update(JSON.stringify(canonical)).digest('hex');
}

export function buildPreviewRecipients({ draft, templateText, ownedStudents, proctor }) {
  const matching = filterStudentsForDraft(ownedStudents, draft);
  const recipients = [];

  for (const student of matching) {
    const phoneCheck = validateParentPhone(student.parent_phone);
    const renderResult = renderStudentMessage(templateText, student, proctor);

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
    } else if (!renderResult.ok) {
      eligible = false;
      blockReason = `Missing value(s): ${renderResult.missingFields.join(', ')}`;
    }

    recipients.push({
      studentId: student.id,
      rollNo: student.roll_no,
      studentName: student.name,
      parentName: student.parent_name,
      parentPhone: phoneCheck.valid ? phoneCheck.normalized : student.parent_phone || '',
      optedOut: Boolean(student.opted_out),
      eligible,
      blockReason,
      renderedText: renderResult.ok ? renderResult.renderedText : '',
    });
  }

  const eligibleItems = recipients.filter((r) => r.eligible);
  const contentHash = computeApprovalHash(eligibleItems);
  const dataFingerprint = computeDataFingerprint(matching);

  return {
    recipients,
    eligibleCount: eligibleItems.length,
    blockedCount: recipients.length - eligibleItems.length,
    contentHash,
    dataFingerprint,
  };
}

// Post-render leak scanner: inspects every rendered message against ALL other students.
// If any other student's name, roll number, or phone appears, blocks the whole batch.
export function scanBatchForLeaks(items, allProctorStudents, proctor = {}, externalStudents = []) {
  const leaks = [];
  const proctorTokens = new Set(
    `${proctor.name || ''} ${proctor.department || ''}`
      .toLowerCase()
      .split(/\W+/)
      .filter(Boolean)
  );

  const studentByRoll = new Map();
  for (const s of allProctorStudents) {
    studentByRoll.set(s.roll_no, s);
  }

  for (const item of items) {
    const target = studentByRoll.get(item.rollNo);
    const text = String(item.renderedText || '');
    const lowerText = text.toLowerCase();
    const compactText = text.replace(/[\s()-]/g, '');

    const targetSafeTokens = new Set(
      `${target?.name || ''} ${target?.parent_name || ''}`
        .toLowerCase()
        .split(/\W+/)
        .filter(Boolean)
    );

    // 0. Catch any roll-number-like token in the message that does not belong to target student
    const rollMatches = text.toUpperCase().match(/\b\d{2}[A-Z0-9]{2,10}\d{3}\b/g) || [];
    const foreignRoll = rollMatches.find((tok) => tok !== item.rollNo);
    if (foreignRoll) {
      const isOwnedOther = studentByRoll.has(foreignRoll);
      leaks.push({
        targetRollNo: item.rollNo,
        leakedRollNo: isOwnedOther ? foreignRoll : 'EXTERNAL',
        reason: isOwnedOther
          ? `Contained another student's roll number (${foreignRoll}).`
          : `Contained a roll number (${foreignRoll}) that does not belong to ${item.rollNo}.`,
      });
      continue;
    }

    const candidates = [
      ...allProctorStudents.map((s) => ({ student: s, isOwnScope: true })),
      ...externalStudents.map((s) => ({ student: s, isOwnScope: false })),
    ];

    for (const { student: other, isOwnScope } of candidates) {
      if (other.roll_no === item.rollNo) continue;

      // 1. Other student's roll number
      const rollEscaped = other.roll_no.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
      if (new RegExp(`\\b${rollEscaped}\\b`, 'i').test(text)) {
        leaks.push({
          targetRollNo: item.rollNo,
          leakedRollNo: isOwnScope ? other.roll_no : 'EXTERNAL',
          reason: isOwnScope
            ? `Contained another student's roll number (${other.roll_no}).`
            : `Contained another student's roll number.`,
        });
        break;
      }

      // 2. Other student's parent phone (skip if siblings legitimately share exact same parent phone)
      const otherPhone = String(other.parent_phone || '').trim();
      const targetPhone = String(target?.parent_phone || item.parentPhone || '').trim();
      if (otherPhone && otherPhone !== targetPhone) {
        const last10 = otherPhone.replace(/\D/g, '').slice(-10);
        if (
          text.includes(otherPhone) ||
          (last10.length === 10 && (text.includes(last10) || compactText.includes(last10)))
        ) {
          leaks.push({
            targetRollNo: item.rollNo,
            leakedRollNo: isOwnScope ? other.roll_no : 'EXTERNAL',
            reason: `Contained another student parent's phone number.`,
          });
          break;
        }
      }

      // 3. Other student's full name or distinct name part (>= 4 chars)
      const otherName = String(other.name || '').trim();
      if (otherName && otherName.toLowerCase() !== String(target?.name || '').trim().toLowerCase()) {
        const fullEscaped = otherName.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
        if (new RegExp(`\\b${fullEscaped}\\b`, 'i').test(lowerText)) {
          leaks.push({
            targetRollNo: item.rollNo,
            leakedRollNo: isOwnScope ? other.roll_no : 'EXTERNAL',
            reason: isOwnScope
              ? `Contained another student's name (${otherName}).`
              : `Contained another student's name.`,
          });
          break;
        }

        const distinctParts = otherName
          .split(/\s+/)
          .filter((part) => {
            const low = part.toLowerCase();
            return low.length >= 4 && !targetSafeTokens.has(low) && !proctorTokens.has(low);
          });

        let partMatched = false;
        for (const part of distinctParts) {
          const partEscaped = part.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
          if (new RegExp(`\\b${partEscaped}\\b`, 'i').test(lowerText)) {
            leaks.push({
              targetRollNo: item.rollNo,
              leakedRollNo: isOwnScope ? other.roll_no : 'EXTERNAL',
              reason: isOwnScope
                ? `Contained another student's name (${part}).`
                : `Contained another student's name.`,
            });
            partMatched = true;
            break;
          }
        }
        if (partMatched) break;
      }
    }
  }

  return {
    clean: leaks.length === 0,
    leaks,
  };
}
