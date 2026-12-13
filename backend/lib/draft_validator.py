import re
from collections import Counter
from .phone import looks_like_phone

WHITELISTED_PLACEHOLDERS = [
    "student_name",
    "roll_no",
    "parent_name",
    "mid1_marks",
    "mid2_marks",
    "semester_results",
    "attendance",
    "fee_due",
    "course_reg_status",
]

PLACEHOLDER_REGEX = re.compile(r"\{([^{}]+)\}")
LITERAL_ROLL_REGEX = re.compile(r"\b[A-Z0-9]{2,12}[A-Z]\d{3}\b", re.IGNORECASE)


def extract_placeholders(template_text: str) -> list[str]:
    return PLACEHOLDER_REGEX.findall(str(template_text or ""))


def ensure_identity_prefix(template_text: str, proctor: dict | None) -> str:
    trimmed = str(template_text or "").strip()
    dept = str((proctor or {}).get("department") or "").strip() or "Department"
    name = str((proctor or {}).get("name") or "").strip() or "Proctor"
    expected_prefix = f"From {name}, {dept}:"
    if trimmed.lower().startswith(f"from {name.lower()}"):
        return trimmed
    return f"{expected_prefix} {trimmed}"


def validate_draft_template(template_text: str, owned_students: list[dict] | None = None) -> dict:
    if not isinstance(template_text, str) or len(template_text.strip()) < 5:
        return {"valid": False, "reason": "Draft template must be at least 5 characters."}
    if len(template_text) > 1500:
        return {"valid": False, "reason": "Draft template cannot exceed 1500 characters."}

    without_valid = re.sub(r"\{[^{}]+\}", "", template_text)
    if "{" in without_valid or "}" in without_valid:
        return {"valid": False, "reason": "Template contains unclosed or malformed { } placeholder braces."}

    placeholders = extract_placeholders(template_text)
    allowed = set(WHITELISTED_PLACEHOLDERS)
    for token in placeholders:
        if token not in allowed:
            allowed_str = ", ".join(f"{{{p}}}" for p in WHITELISTED_PLACEHOLDERS)
            return {
                "valid": False,
                "reason": f'Unknown placeholder "{{{token}}}". Allowed placeholders: {allowed_str}',
            }

    roll_match = LITERAL_ROLL_REGEX.search(template_text)
    if roll_match:
        return {
            "valid": False,
            "reason": f'Draft template must not contain literal roll number "{roll_match.group(0)}". Use {{roll_no}} instead.',
        }

    for chunk in re.findall(r"[+\d][\d\s\-()]{6,}\d", template_text):
        if looks_like_phone(chunk):
            return {"valid": False, "reason": "Draft template must not contain a literal phone number."}

    lower_template = template_text.lower()
    for student in owned_students or []:
        full_name = str(student.get("name") or "").strip()
        if len(full_name) >= 3:
            if re.search(rf"\b{re.escape(full_name)}\b", lower_template, re.IGNORECASE):
                return {
                    "valid": False,
                    "reason": f'Draft template must not contain literal student name "{full_name}". Use {{student_name}} instead.',
                }
            for part in [p for p in full_name.split() if len(p) >= 4]:
                if re.search(rf"\b{re.escape(part)}\b", lower_template, re.IGNORECASE):
                    return {
                        "valid": False,
                        "reason": f'Draft template must not contain literal student name "{part}". Use {{student_name}} instead.',
                    }

    return {"valid": True, "placeholders": placeholders}


def verify_translation_placeholders(original_template: str, translated_template: str) -> dict:
    if not isinstance(translated_template, str) or not translated_template.strip():
        return {"valid": False, "reason": "Translated text cannot be empty."}

    without_valid = re.sub(r"\{[^{}]+\}", "", translated_template)
    if "{" in without_valid or "}" in without_valid:
        return {"valid": False, "reason": "Translation contains broken placeholder braces."}

    orig_tokens = extract_placeholders(original_template)
    trans_tokens = extract_placeholders(translated_template)
    if len(orig_tokens) != len(trans_tokens):
        return {"valid": False, "reason": "Translation changed the number of placeholders."}

    orig_counts = Counter(orig_tokens)
    trans_counts = Counter(trans_tokens)
    for token, count in orig_counts.items():
        if trans_counts.get(token) != count:
            return {"valid": False, "reason": f'Translation broke or altered placeholder "{{{token}}}".'}

    return {"valid": True}


def validate_poll_draft(question: str | None, options: list | None) -> dict:
    clean_q = question.strip() if isinstance(question, str) else ""
    if len(clean_q) < 5 or len(clean_q) > 300:
        return {"valid": False, "reason": "Poll question must be between 5 and 300 characters."}

    if not isinstance(options, list) or len(options) < 2 or len(options) > 10:
        return {"valid": False, "reason": "Poll must have between 2 and 10 options."}

    clean_options = []
    seen = set()
    for raw_opt in options:
        opt = raw_opt.strip() if isinstance(raw_opt, str) else ""
        if not opt:
            return {"valid": False, "reason": "Poll options cannot be empty."}
        if len(opt) > 20:
            return {
                "valid": False,
                "reason": f'Poll option "{opt}" exceeds the 20-character WhatsApp button limit ({len(opt)} chars).',
            }
        key = opt.lower()
        if key in seen:
            return {"valid": False, "reason": f'Duplicate poll option "{opt}".'}
        seen.add(key)
        clean_options.append(opt)

    return {"valid": True, "question": clean_q, "options": clean_options}
