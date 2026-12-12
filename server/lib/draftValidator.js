import { looksLikePhone } from './phone.js';

export const WHITELISTED_PLACEHOLDERS = [
  'student_name',
  'roll_no',
  'parent_name',
  'mid1_marks',
  'mid2_marks',
  'semester_results',
  'attendance',
  'fee_due',
  'course_reg_status',
];

const PLACEHOLDER_REGEX = /\{([^{}]+)\}/g;
const LITERAL_ROLL_REGEX = /\b[A-Z0-9]{2,12}[A-Z]\d{3}\b/i;

export function extractPlaceholders(templateText) {
  const tokens = [];
  const text = String(templateText || '');
  let match;
  PLACEHOLDER_REGEX.lastIndex = 0;
  while ((match = PLACEHOLDER_REGEX.exec(text)) !== null) {
    tokens.push(match[1]);
  }
  return tokens;
}

export function ensureIdentityPrefix(templateText, proctor) {
  const trimmed = String(templateText || '').trim();
  const dept = String(proctor?.department || '').trim() || 'Department';
  const name = String(proctor?.name || '').trim() || 'Proctor';
  const expectedPrefix = `From ${name}, ${dept}:`;

  if (trimmed.toLowerCase().startsWith(`from ${name.toLowerCase()}`)) {
    return trimmed;
  }
  return `${expectedPrefix} ${trimmed}`;
}

export function validateDraftTemplate(templateText, ownedStudents = []) {
  if (typeof templateText !== 'string' || templateText.trim().length < 5) {
    return { valid: false, reason: 'Draft template must be at least 5 characters.' };
  }
  if (templateText.length > 1500) {
    return { valid: false, reason: 'Draft template cannot exceed 1500 characters.' };
  }

  // Check balanced braces so malformed placeholders like "{student_name" are rejected.
  const withoutValidBraces = templateText.replace(/\{[^{}]+\}/g, '');
  if (withoutValidBraces.includes('{') || withoutValidBraces.includes('}')) {
    return { valid: false, reason: 'Template contains unclosed or malformed { } placeholder braces.' };
  }

  // Reject any unknown placeholder not on the whitelist.
  const placeholders = extractPlaceholders(templateText);
  const allowedSet = new Set(WHITELISTED_PLACEHOLDERS);
  for (const token of placeholders) {
    if (!allowedSet.has(token)) {
      return {
        valid: false,
        reason: `Unknown placeholder "{${token}}". Allowed placeholders: ${WHITELISTED_PLACEHOLDERS.map((p) => `{${p}}`).join(', ')}`,
      };
    }
  }

  // Reject literal roll numbers.
  const rollMatch = LITERAL_ROLL_REGEX.exec(templateText);
  if (rollMatch) {
    return {
      valid: false,
      reason: `Draft template must not contain literal roll number "${rollMatch[0]}". Use {roll_no} instead.`,
    };
  }

  // Reject literal phone numbers (sequences of 7+ phone digits).
  const numericChunks = templateText.match(/[+\d][\d\s\-()]{6,}\d/g) || [];
  for (const chunk of numericChunks) {
    if (looksLikePhone(chunk)) {
      return {
        valid: false,
        reason: 'Draft template must not contain a literal phone number.',
      };
    }
  }

  // Reject literal student names from the proctor's own list.
  const lowerTemplate = templateText.toLowerCase();
  for (const student of ownedStudents) {
    const fullName = String(student?.name || '').trim();
    if (fullName.length >= 3) {
      const escaped = fullName.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
      if (new RegExp(`\\b${escaped}\\b`, 'i').test(lowerTemplate)) {
        return {
          valid: false,
          reason: `Draft template must not contain literal student name "${fullName}". Use {student_name} instead.`,
        };
      }

      // Also check individual first/last name tokens (>= 4 chars) to block partial literal names.
      const parts = fullName.split(/\s+/).filter((p) => p.length >= 4);
      for (const part of parts) {
        const partEscaped = part.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
        if (new RegExp(`\\b${partEscaped}\\b`, 'i').test(lowerTemplate)) {
          return {
            valid: false,
            reason: `Draft template must not contain literal student name "${part}". Use {student_name} instead.`,
          };
        }
      }
    }
  }

  return { valid: true, placeholders };
}

export function verifyTranslationPlaceholders(originalTemplate, translatedTemplate) {
  if (typeof translatedTemplate !== 'string' || !translatedTemplate.trim()) {
    return { valid: false, reason: 'Translated text cannot be empty.' };
  }

  const withoutValidBraces = translatedTemplate.replace(/\{[^{}]+\}/g, '');
  if (withoutValidBraces.includes('{') || withoutValidBraces.includes('}')) {
    return { valid: false, reason: 'Translation contains broken placeholder braces.' };
  }

  const origTokens = extractPlaceholders(originalTemplate);
  const transTokens = extractPlaceholders(translatedTemplate);

  if (origTokens.length !== transTokens.length) {
    return {
      valid: false,
      reason: 'Translation changed the number of placeholders.',
    };
  }

  const countMap = (arr) => {
    const map = new Map();
    for (const item of arr) {
      map.set(item, (map.get(item) || 0) + 1);
    }
    return map;
  };

  const origCounts = countMap(origTokens);
  const transCounts = countMap(transTokens);

  for (const [token, count] of origCounts.entries()) {
    if (transCounts.get(token) !== count) {
      return {
        valid: false,
        reason: `Translation broke or altered placeholder "{${token}}".`,
      };
    }
  }

  return { valid: true };
}

export function validatePollDraft({ question, options }) {
  const cleanQuestion = typeof question === 'string' ? question.trim() : '';
  if (cleanQuestion.length < 5 || cleanQuestion.length > 300) {
    return { valid: false, reason: 'Poll question must be between 5 and 300 characters.' };
  }

  if (!Array.isArray(options) || options.length < 2 || options.length > 10) {
    return { valid: false, reason: 'Poll must have between 2 and 10 options.' };
  }

  const cleanOptions = [];
  const seen = new Set();

  for (const rawOpt of options) {
    const opt = typeof rawOpt === 'string' ? rawOpt.trim() : '';
    if (!opt) {
      return { valid: false, reason: 'Poll options cannot be empty.' };
    }
    if (opt.length > 20) {
      return {
        valid: false,
        reason: `Poll option "${opt}" exceeds the 20-character WhatsApp button limit (${opt.length} chars).`,
      };
    }
    const key = opt.toLowerCase();
    if (seen.has(key)) {
      return { valid: false, reason: `Duplicate poll option "${opt}".` };
    }
    seen.add(key);
    cleanOptions.push(opt);
  }

  return {
    valid: true,
    question: cleanQuestion,
    options: cleanOptions,
  };
}
