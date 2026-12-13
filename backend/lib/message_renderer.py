import hashlib
import json
import re
from .draft_validator import ensure_identity_prefix, extract_placeholders
from .phone import validate_parent_phone


def _parse_attendance_percent(raw) -> float | None:
    s = str(raw or "").replace("%", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def _parse_fee_amount(raw) -> float:
    cleaned = re.sub(r"[^0-9.-]", "", str(raw or ""))
    try:
        return float(cleaned)
    except ValueError:
        return 0.0


def filter_students_for_draft(owned_students: list[dict], draft: dict) -> list[dict]:
    flt = (draft or {}).get("recipient_filter") or "all"
    if flt == "fee_due":
        return [s for s in owned_students if _parse_fee_amount(s.get("fee_due")) > 0]
    if flt == "low_attendance":
        return [
            s
            for s in owned_students
            if (pct := _parse_attendance_percent(s.get("attendance"))) is not None and pct < 75
        ]
    if flt == "course_pending":
        return [
            s
            for s in owned_students
            if "pending" in str(s.get("course_reg_status") or "").lower()
        ]
    if flt == "custom_rolls":
        try:
            parsed = json.loads((draft or {}).get("target_rolls_json") or "[]")
            target_set = {str(r).strip().upper() for r in parsed} if isinstance(parsed, list) else set()
        except Exception:
            target_set = set()
        return [s for s in owned_students if s.get("roll_no") in target_set]
    return owned_students


def render_student_message(template_text: str, student: dict, proctor: dict) -> dict:
    full_template = ensure_identity_prefix(template_text, proctor)
    tokens = extract_placeholders(full_template)

    field_values = {
        "student_name": str(student.get("name") or "").strip(),
        "roll_no": str(student.get("roll_no") or "").strip(),
        "parent_name": str(student.get("parent_name") or "").strip(),
        "mid1_marks": str(student.get("mid1_marks") or "").strip(),
        "mid2_marks": str(student.get("mid2_marks") or "").strip(),
        "semester_results": str(student.get("semester_results") or "").strip(),
        "attendance": str(student.get("attendance") or "").strip(),
        "fee_due": str(student.get("fee_due") or "").strip(),
        "course_reg_status": str(student.get("course_reg_status") or "").strip(),
    }

    missing = []
    for tok in tokens:
        if not field_values.get(tok):
            if tok not in missing:
                missing.append(tok)

    if missing:
        return {"ok": False, "missingFields": missing, "renderedText": ""}

    rendered = re.sub(
        r"\{([^{}]+)\}",
        lambda m: field_values.get(m.group(1), ""),
        full_template,
    )
    return {"ok": True, "missingFields": [], "renderedText": rendered}


def compute_data_fingerprint(students: list[dict]) -> str:
    normalized = [
        {
            "roll_no": s.get("roll_no"),
            "name": s.get("name"),
            "parent_name": s.get("parent_name"),
            "parent_phone": s.get("parent_phone"),
            "consent_confirmed_at": s.get("consent_confirmed_at"),
            "opted_out": bool(s.get("opted_out")),
            "mid1_marks": s.get("mid1_marks"),
            "mid2_marks": s.get("mid2_marks"),
            "semester_results": s.get("semester_results"),
            "attendance": s.get("attendance"),
            "fee_due": s.get("fee_due"),
            "course_reg_status": s.get("course_reg_status"),
        }
        for s in sorted(students, key=lambda x: str(x.get("roll_no") or ""))
    ]
    payload = json.dumps(normalized, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def compute_approval_hash(items: list[dict]) -> str:
    canonical = [
        {
            "rollNo": str(item.get("rollNo") or "").strip().upper(),
            "parentPhone": str(item.get("parentPhone") or "").strip(),
            "renderedText": str(item.get("renderedText") or "").strip(),
        }
        for item in sorted(items, key=lambda x: str(x.get("rollNo") or ""))
    ]
    payload = json.dumps(canonical, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def build_preview_recipients(
    *,
    draft: dict,
    template_text: str,
    owned_students: list[dict],
    proctor: dict,
) -> dict:
    matching = filter_students_for_draft(owned_students, draft)
    recipients = []

    for student in matching:
        phone_check = validate_parent_phone(student.get("parent_phone"))
        render_res = render_student_message(template_text, student, proctor)

        eligible = True
        block_reason = None
        if student.get("opted_out"):
            eligible = False
            block_reason = "Parent opted out (STOP)"
        elif not student.get("consent_confirmed_at"):
            eligible = False
            block_reason = "Parent consent not confirmed"
        elif not phone_check["valid"]:
            eligible = False
            block_reason = phone_check["reason"]
        elif not render_res["ok"]:
            eligible = False
            block_reason = f"Missing value(s): {', '.join(render_res['missingFields'])}"

        recipients.append(
            {
                "studentId": student.get("id"),
                "rollNo": student.get("roll_no"),
                "studentName": student.get("name"),
                "parentName": student.get("parent_name"),
                "parentPhone": phone_check["normalized"] if phone_check["valid"] else (student.get("parent_phone") or ""),
                "optedOut": bool(student.get("opted_out")),
                "eligible": eligible,
                "blockReason": block_reason,
                "renderedText": render_res["renderedText"] if render_res["ok"] else "",
            }
        )

    eligible_items = [r for r in recipients if r["eligible"]]
    return {
        "recipients": recipients,
        "eligibleCount": len(eligible_items),
        "blockedCount": len(recipients) - len(eligible_items),
        "contentHash": compute_approval_hash(eligible_items),
        "dataFingerprint": compute_data_fingerprint(matching),
    }


def scan_batch_for_leaks(
    items: list[dict],
    all_proctor_students: list[dict],
    proctor: dict | None = None,
    external_students: list[dict] | None = None,
) -> dict:
    leaks = []
    proctor = proctor or {}
    proctor_tokens = {
        tok
        for tok in re.split(r"\W+", f"{proctor.get('name', '')} {proctor.get('department', '')}".lower())
        if tok
    }

    student_by_roll = {s["roll_no"]: s for s in all_proctor_students}
    candidates = [
        *[{"student": s, "isOwnScope": True} for s in all_proctor_students],
        *[{"student": s, "isOwnScope": False} for s in (external_students or [])],
    ]

    expected_prefix_lower = ensure_identity_prefix("", proctor).strip().lower()

    for item in items:
        target = student_by_roll.get(item["rollNo"])
        text = str(item.get("renderedText") or "")
        lower_text = text.lower()
        body_lower = (
            lower_text[len(expected_prefix_lower):].strip()
            if expected_prefix_lower and lower_text.startswith(expected_prefix_lower)
            else lower_text
        )
        compact_text = re.sub(r"[\s()-]", "", text)

        target_safe_tokens = {
            tok
            for tok in re.split(
                r"\W+",
                f"{(target or {}).get('name', '')} {(target or {}).get('parent_name', '')}".lower(),
            )
            if tok
        }

        roll_matches = re.findall(r"\b\d{2}[A-Z0-9]{2,10}\d{3}\b", text.upper())
        foreign_roll = next((tok for tok in roll_matches if tok != item["rollNo"]), None)
        if foreign_roll:
            is_owned_other = foreign_roll in student_by_roll
            leaks.append(
                {
                    "targetRollNo": item["rollNo"],
                    "leakedRollNo": foreign_roll if is_owned_other else "EXTERNAL",
                    "reason": (
                        f"Contained another student's roll number ({foreign_roll})."
                        if is_owned_other
                        else f"Contained a roll number ({foreign_roll}) that does not belong to {item['rollNo']}."
                    ),
                }
            )
            continue

        for cand in candidates:
            other = cand["student"]
            is_own = cand["isOwnScope"]
            if other["roll_no"] == item["rollNo"]:
                continue

            if re.search(rf"\b{re.escape(other['roll_no'])}\b", text, re.IGNORECASE):
                leaks.append(
                    {
                        "targetRollNo": item["rollNo"],
                        "leakedRollNo": other["roll_no"] if is_own else "EXTERNAL",
                        "reason": (
                            f"Contained another student's roll number ({other['roll_no']})."
                            if is_own
                            else "Contained another student's roll number."
                        ),
                    }
                )
                break

            other_phone = str(other.get("parent_phone") or "").strip()
            target_phone = str((target or {}).get("parent_phone") or item.get("parentPhone") or "").strip()
            if other_phone and other_phone != target_phone:
                last10 = re.sub(r"\D", "", other_phone)[-10:]
                if other_phone in text or (len(last10) == 10 and (last10 in text or last10 in compact_text)):
                    leaks.append(
                        {
                            "targetRollNo": item["rollNo"],
                            "leakedRollNo": other["roll_no"] if is_own else "EXTERNAL",
                            "reason": "Contained another student parent's phone number.",
                        }
                    )
                    break

            other_name = str(other.get("name") or "").strip()
            target_name = str((target or {}).get("name") or "").strip().lower()
            if other_name and other_name.lower() != target_name:
                if re.search(rf"\b{re.escape(other_name)}\b", body_lower, re.IGNORECASE):
                    leaks.append(
                        {
                            "targetRollNo": item["rollNo"],
                            "leakedRollNo": other["roll_no"] if is_own else "EXTERNAL",
                            "reason": (
                                f"Contained another student's name ({other_name})."
                                if is_own
                                else "Contained another student's name."
                            ),
                        }
                    )
                    break

                distinct_parts = [
                    p
                    for p in other_name.split()
                    if len(p) >= 4 and p.lower() not in target_safe_tokens and p.lower() not in proctor_tokens
                ]
                matched_part = next(
                    (p for p in distinct_parts if re.search(rf"\b{re.escape(p)}\b", body_lower, re.IGNORECASE)),
                    None,
                )
                if matched_part:
                    leaks.append(
                        {
                            "targetRollNo": item["rollNo"],
                            "leakedRollNo": other["roll_no"] if is_own else "EXTERNAL",
                            "reason": (
                                f"Contained another student's name ({matched_part})."
                                if is_own
                                else "Contained another student's name."
                            ),
                        }
                    )
                    break

    return {"clean": len(leaks) == 0, "leaks": leaks}
