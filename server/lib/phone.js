// Phone number validation, normalization, and detection for Gemini masking.

export function validateParentPhone(rawValue) {
  if (rawValue === null || rawValue === undefined) {
    return { valid: false, normalized: '', missing: true, reason: 'Phone number is missing.' };
  }

  const trimmed = String(rawValue).trim();
  if (!trimmed) {
    return { valid: false, normalized: '', missing: true, reason: 'Phone number is missing.' };
  }

  // Strip common formatting punctuation (-, spaces, parentheses) only; reject letters or invalid chars.
  if (/[a-zA-Z]/.test(trimmed)) {
    return { valid: false, normalized: '', missing: false, reason: 'Phone number contains letters.' };
  }

  const compact = trimmed.replace(/[\s\-()]/g, '');
  if (!/^\+?\d+$/.test(compact)) {
    return { valid: false, normalized: '', missing: false, reason: 'Phone number has invalid characters.' };
  }

  // Normalize 10-digit domestic mobile numbers to +91...; require 10..15 digits with + country code otherwise.
  let normalized = compact;
  if (!normalized.startsWith('+')) {
    if (normalized.length === 10 && /^[6-9]\d{9}$/.test(normalized)) {
      normalized = `+91${normalized}`;
    } else if (normalized.length >= 11 && normalized.length <= 15) {
      normalized = `+${normalized}`;
    } else {
      return {
        valid: false,
        normalized: '',
        missing: false,
        reason: 'Phone number must be 10 digits or include a valid country code (10–15 digits).',
      };
    }
  }

  const digitsOnly = normalized.slice(1);
  if (digitsOnly.length < 10 || digitsOnly.length > 15) {
    return {
      valid: false,
      normalized: '',
      missing: false,
      reason: 'Phone number length must be 10 to 15 digits.',
    };
  }

  return {
    valid: true,
    normalized,
    missing: false,
    reason: null,
  };
}

// Detect whether a cell looks like a phone number so it is always masked before any Gemini call.
export function looksLikePhone(rawValue) {
  if (rawValue === null || rawValue === undefined) return false;
  const text = String(rawValue).trim();
  if (!text) return false;
  // Match strings made mostly of digits/phone separators with at least 7 digits (excluding roll-like alphanumeric prefixes).
  if (/[a-zA-Z]{2,}/.test(text)) return false;
  const digits = text.replace(/\D/g, '');
  return digits.length >= 7 && digits.length <= 15 && /^[+\d\s\-().]+$/.test(text);
}
