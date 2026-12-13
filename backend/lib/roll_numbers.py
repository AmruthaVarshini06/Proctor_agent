import re

ROLL_REGEX = re.compile(r"^(\d{2}B(?:11|21)[A-Z]+)(\d{3})$")


def parse_roll_number(raw_value) -> dict:
    if not isinstance(raw_value, str):
        return {"valid": False, "normalized": "", "reason": "Roll number must be text."}

    normalized = raw_value.strip().upper()
    if not normalized:
        return {"valid": False, "normalized": "", "reason": "Roll number cannot be empty."}

    match = ROLL_REGEX.match(normalized)
    if not match or int(normalized[:2]) < 24:
        return {
            "valid": False,
            "normalized": normalized,
            "reason": "Expected B11 or B21 series roll number (year 24+, e.g. 24B11IT001, 27B21IT001).",
        }

    prefix, serial_str = match.group(1), match.group(2)
    serial = int(serial_str)
    if serial < 1 or serial > 999:
        return {
            "valid": False,
            "normalized": normalized,
            "reason": "Serial number must be between 001 and 999.",
        }

    return {
        "valid": True,
        "normalized": normalized,
        "prefix": prefix,
        "serial": serial,
        "serialStr": serial_str,
    }


def format_roll_number(prefix: str, serial: int) -> str:
    return f"{str(prefix).strip().upper()}{int(serial):03d}"


def parse_roll_range(start_raw: str, end_raw: str) -> dict:
    start = parse_roll_number(start_raw)
    if not start["valid"]:
        return {"valid": False, "error": f"Start roll invalid: {start['reason']}"}

    end = parse_roll_number(end_raw)
    if not end["valid"]:
        return {"valid": False, "error": f"End roll invalid: {end['reason']}"}

    if start["prefix"] != end["prefix"]:
        return {
            "valid": False,
            "error": (
                f'Prefix mismatch: start uses "{start["prefix"]}" while end uses "{end["prefix"]}". '
                "Add a separate range for each prefix."
            ),
        }

    if start["serial"] > end["serial"]:
        return {
            "valid": False,
            "error": f"Start serial ({start['serialStr']}) cannot be greater than end serial ({end['serialStr']}).",
        }

    return {
        "valid": True,
        "prefix": start["prefix"],
        "startSerial": start["serial"],
        "endSerial": end["serial"],
        "startRoll": start["normalized"],
        "endRoll": end["normalized"],
    }


def ranges_overlap(candidate: dict, existing_ranges: list[dict]) -> dict | None:
    for existing in existing_ranges:
        if existing["prefix"] != candidate["prefix"]:
            continue
        if candidate["startSerial"] <= existing["end_serial"] and candidate["endSerial"] >= existing["start_serial"]:
            return existing
    return None


def is_roll_owned_by_ranges(raw_roll, ranges: list[dict]) -> dict:
    parsed = parse_roll_number(raw_roll if isinstance(raw_roll, str) else str(raw_roll or ""))
    if not parsed["valid"]:
        return {
            "valid": False,
            "owned": False,
            "normalized": parsed["normalized"],
            "reason": parsed["reason"],
            "matchedRange": None,
        }

    matched_range = next(
        (
            r
            for r in ranges
            if r["prefix"] == parsed["prefix"] and r["start_serial"] <= parsed["serial"] <= r["end_serial"]
        ),
        None,
    )

    return {
        "valid": True,
        "owned": matched_range is not None,
        "normalized": parsed["normalized"],
        "prefix": parsed["prefix"],
        "serial": parsed["serial"],
        "reason": None if matched_range else "Roll number is outside your allotted ranges.",
        "matchedRange": matched_range,
    }
