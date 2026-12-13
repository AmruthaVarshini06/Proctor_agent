import re


def mask_phone(phone: str | None) -> str:
    if not phone:
        return ""
    s = str(phone).strip()
    if len(s) <= 4:
        return "****"
    return "*" * (len(s) - 4) + s[-4:]


def validate_parent_phone(raw_value) -> dict:
    if raw_value is None:
        return {"valid": False, "normalized": "", "missing": True, "reason": "Phone number is missing."}

    trimmed = str(raw_value).strip()
    if not trimmed:
        return {"valid": False, "normalized": "", "missing": True, "reason": "Phone number is missing."}

    if re.search(r"[a-zA-Z]", trimmed):
        return {"valid": False, "normalized": "", "missing": False, "reason": "Phone number contains letters."}

    compact = re.sub(r"[\s\-()]", "", trimmed)
    if not re.match(r"^\+?\d+$", compact):
        return {"valid": False, "normalized": "", "missing": False, "reason": "Phone number has invalid characters."}

    normalized = compact
    if not normalized.startswith("+"):
        if len(normalized) == 10 and re.match(r"^[6-9]\d{9}$", normalized):
            normalized = f"+91{normalized}"
        elif 11 <= len(normalized) <= 15:
            normalized = f"+{normalized}"
        else:
            return {
                "valid": False,
                "normalized": "",
                "missing": False,
                "reason": "Phone number must be 10 digits or include a valid country code (10–15 digits).",
            }

    digits_only = normalized[1:]
    if len(digits_only) < 10 or len(digits_only) > 15:
        return {
            "valid": False,
            "normalized": "",
            "missing": False,
            "reason": "Phone number length must be 10 to 15 digits.",
        }

    return {"valid": True, "normalized": normalized, "missing": False, "reason": None}


def looks_like_phone(raw_value) -> bool:
    if raw_value is None:
        return False
    text = str(raw_value).strip()
    if not text:
        return False
    if re.search(r"[a-zA-Z]{2,}", text):
        return False
    digits = re.sub(r"\D", "", text)
    return 7 <= len(digits) <= 15 and bool(re.match(r"^[+\d\s\-().]+$", text))
