// Pure roll-number parsing, validation, and ownership logic.
// Format: prefix ending in a letter + exact 3-digit serial (001..999), e.g. 24B11IT001.

const ROLL_REGEX = /^([A-Z0-9]+[A-Z])(\d{3})$/;

export function parseRollNumber(rawValue) {
  if (typeof rawValue !== 'string') {
    return { valid: false, normalized: '', reason: 'Roll number must be text.' };
  }

  // Trim outer spaces and uppercase only; never silently remove internal spaces or punctuation.
  const normalized = rawValue.trim().toUpperCase();
  if (!normalized) {
    return { valid: false, normalized: '', reason: 'Roll number cannot be empty.' };
  }

  const match = ROLL_REGEX.exec(normalized);
  if (!match) {
    return {
      valid: false,
      normalized,
      reason: 'Expected format like 24B11IT001 (prefix + 3-digit serial, no spaces or symbols).',
    };
  }

  const prefix = match[1];
  const serialStr = match[2];
  const serial = Number(serialStr);

  if (serial < 1 || serial > 999) {
    return {
      valid: false,
      normalized,
      reason: 'Serial number must be between 001 and 999.',
    };
  }

  return {
    valid: true,
    normalized,
    prefix,
    serial,
    serialStr,
  };
}

export function formatRollNumber(prefix, serial) {
  return `${String(prefix).trim().toUpperCase()}${String(serial).padStart(3, '0')}`;
}

export function parseRollRange(startRaw, endRaw) {
  const start = parseRollNumber(startRaw);
  if (!start.valid) {
    return { valid: false, error: `Start roll invalid: ${start.reason}` };
  }

  const end = parseRollNumber(endRaw);
  if (!end.valid) {
    return { valid: false, error: `End roll invalid: ${end.reason}` };
  }

  if (start.prefix !== end.prefix) {
    return {
      valid: false,
      error: `Prefix mismatch: start uses "${start.prefix}" while end uses "${end.prefix}". Add a separate range for each prefix.`,
    };
  }

  if (start.serial > end.serial) {
    return {
      valid: false,
      error: `Start serial (${start.serialStr}) cannot be greater than end serial (${end.serialStr}).`,
    };
  }

  return {
    valid: true,
    prefix: start.prefix,
    startSerial: start.serial,
    endSerial: end.serial,
    startRoll: start.normalized,
    endRoll: end.normalized,
  };
}

export function rangesOverlap(candidate, existingRanges) {
  for (const existing of existingRanges) {
    if (existing.prefix !== candidate.prefix) continue;
    const overlaps =
      candidate.startSerial <= existing.end_serial &&
      candidate.endSerial >= existing.start_serial;
    if (overlaps) {
      return existing;
    }
  }
  return null;
}

export function isRollOwnedByRanges(rawRoll, ranges) {
  const parsed = parseRollNumber(rawRoll);
  if (!parsed.valid) {
    return {
      valid: false,
      owned: false,
      normalized: parsed.normalized,
      reason: parsed.reason,
      matchedRange: null,
    };
  }

  const matchedRange =
    ranges.find(
      (range) =>
        range.prefix === parsed.prefix &&
        parsed.serial >= range.start_serial &&
        parsed.serial <= range.end_serial
    ) || null;

  return {
    valid: true,
    owned: Boolean(matchedRange),
    normalized: parsed.normalized,
    prefix: parsed.prefix,
    serial: parsed.serial,
    reason: matchedRange ? null : 'Roll number is outside your allotted ranges.',
    matchedRange,
  };
}
