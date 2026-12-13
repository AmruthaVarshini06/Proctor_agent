import json
import re
import sqlite3
from google.genai import types
from .draft_validator import ensure_identity_prefix, validate_draft_template, validate_poll_draft
from .roll_numbers import is_roll_owned_by_ranges

SAFE_READ_FIELDS = {
    "roll_no",
    "name",
    "parent_name",
    "mid1_marks",
    "mid2_marks",
    "semester_results",
    "attendance",
    "fee_due",
    "course_reg_status",
}

ALLOWED_FILTERS = {"all", "fee_due", "low_attendance", "course_pending", "custom_rolls"}

AGENT_TOOL_DECLARATIONS = [
    types.FunctionDeclaration(
        name="search_students",
        description="Search the logged-in proctor allotted students by category or text query. Never returns phone numbers.",
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={
                "filterType": types.Schema(
                    type=types.Type.STRING,
                    description='Filter group: "all", "fee_due", "low_attendance", "course_pending", or "search".',
                ),
                "query": types.Schema(
                    type=types.Type.STRING,
                    description='Optional student name or roll number filter when filterType is "search".',
                ),
                "attendanceThreshold": types.Schema(
                    type=types.Type.NUMBER,
                    description='Optional numeric attendance threshold (default 75) when filterType is "low_attendance".',
                ),
            },
            required=["filterType"],
        ),
    ),
    types.FunctionDeclaration(
        name="get_student_fields",
        description="Retrieve specific academic fields (excluding phone numbers) for the logged-in proctor allotted students.",
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={
                "fields": types.Schema(
                    type=types.Type.ARRAY,
                    items=types.Schema(type=types.Type.STRING),
                    description="Allowed fields: roll_no, name, parent_name, mid1_marks, mid2_marks, semester_results, attendance, fee_due, course_reg_status.",
                )
            },
            required=["fields"],
        ),
    ),
    types.FunctionDeclaration(
        name="create_message_draft",
        description="Save a message template draft using whitelisted placeholders. Does NOT send any message.",
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={
                "title": types.Schema(type=types.Type.STRING, description="Short title describing the message draft."),
                "templateText": types.Schema(
                    type=types.Type.STRING,
                    description="Message template using ONLY whitelisted placeholders like {student_name}, {roll_no}, {mid2_marks}, {attendance}, {fee_due}. Never include literal student names, roll numbers, or phone numbers.",
                ),
                "recipientFilter": types.Schema(
                    type=types.Type.STRING,
                    description='Target recipient subset: "all", "fee_due", "low_attendance", "course_pending", or "custom_rolls".',
                ),
                "targetRolls": types.Schema(
                    type=types.Type.ARRAY,
                    items=types.Schema(type=types.Type.STRING),
                    description='Optional roll numbers when recipientFilter is "custom_rolls".',
                ),
            },
            required=["title", "templateText", "recipientFilter"],
        ),
    ),
    types.FunctionDeclaration(
        name="create_poll_draft",
        description="Save a poll draft with a question and 2 to 10 short options (max 20 chars each). Does NOT send the poll.",
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={
                "question": types.Schema(type=types.Type.STRING, description="Clear question for parents to answer."),
                "options": types.Schema(
                    type=types.Type.ARRAY,
                    items=types.Schema(type=types.Type.STRING),
                    description="2 to 10 answer options, each 20 characters or fewer.",
                ),
                "recipientFilter": types.Schema(
                    type=types.Type.STRING,
                    description='Target recipient subset: "all", "fee_due", "low_attendance", or "course_pending".',
                ),
            },
            required=["question", "options"],
        ),
    ),
]


def _parse_attendance(raw) -> float | None:
    try:
        return float(str(raw or "").replace("%", "").strip())
    except ValueError:
        return None


def _parse_fee(raw) -> float:
    try:
        return float(re.sub(r"[^0-9.-]", "", str(raw or "")))
    except ValueError:
        return 0.0


def get_owned_students_for_proctor(db: sqlite3.Connection, proctor_id: int) -> dict:
    ranges = db.execute(
        "SELECT id, prefix, start_serial, end_serial FROM roll_ranges WHERE proctor_id = ?",
        (proctor_id,),
    ).fetchall()
    rows = db.execute(
        """
        SELECT id, roll_no, name, parent_name, parent_phone, consent_confirmed_at, opted_out,
               mid1_marks, mid2_marks, semester_results, attendance, fee_due, course_reg_status
        FROM students WHERE proctor_id = ? ORDER BY roll_no ASC
        """,
        (proctor_id,),
    ).fetchall()
    return {
        "ranges": ranges,
        "students": [r for r in rows if is_roll_owned_by_ranges(r["roll_no"], ranges)["owned"]],
    }


def _sanitize_student_for_model(row: dict) -> dict:
    return {
        "roll_no": row["roll_no"],
        "name": row["name"],
        "parent_name": row["parent_name"],
        "hasParentPhone": bool(row["parent_phone"]),
        "consentConfirmed": bool(row["consent_confirmed_at"]),
        "optedOut": bool(row["opted_out"]),
        "mid1_marks": row["mid1_marks"],
        "mid2_marks": row["mid2_marks"],
        "semester_results": row["semester_results"],
        "attendance": row["attendance"],
        "fee_due": row["fee_due"],
        "course_reg_status": row["course_reg_status"],
    }


def execute_locked_agent_tool(
    *, db: sqlite3.Connection, proctor: dict, tool_name: str, args: dict
) -> dict:
    owned_data = get_owned_students_for_proctor(db, proctor["id"])
    ranges = owned_data["ranges"]
    students = owned_data["students"]

    if tool_name == "search_students":
        flt = str(args.get("filterType") or "all")
        query = str(args.get("query") or "").strip().lower()
        try:
            threshold = float(args.get("attendanceThreshold")) if args.get("attendanceThreshold") is not None else 75.0
        except (TypeError, ValueError):
            threshold = 75.0

        matched = students
        if flt == "fee_due":
            matched = [s for s in students if _parse_fee(s["fee_due"]) > 0]
        elif flt == "low_attendance":
            matched = [s for s in students if (pct := _parse_attendance(s["attendance"])) is not None and pct < threshold]
        elif flt == "course_pending":
            matched = [s for s in students if "pending" in str(s["course_reg_status"] or "").lower()]
        elif flt == "search" and query:
            matched = [
                s
                for s in students
                if query in s["roll_no"].lower()
                or query in s["name"].lower()
                or query in s["parent_name"].lower()
            ]

        return {
            "ok": True,
            "count": len(matched),
            "students": [_sanitize_student_for_model(s) for s in matched],
        }

    if tool_name == "get_student_fields":
        raw_fields = args.get("fields")
        requested = [f for f in raw_fields if f in SAFE_READ_FIELDS] if isinstance(raw_fields, list) else ["roll_no", "name"]
        fields_to_use = requested or ["roll_no", "name"]

        result_students = []
        for row in students:
            entry = {
                "roll_no": row["roll_no"],
                "hasParentPhone": bool(row["parent_phone"]),
                "optedOut": bool(row["opted_out"]),
            }
            for f in fields_to_use:
                entry[f] = row[f]
            result_students.append(entry)

        return {"ok": True, "count": len(students), "students": result_students}

    if tool_name == "create_message_draft":
        title = str(args.get("title") or "Parent Update").strip()[:120] or "Parent Update"
        raw_template = str(args.get("templateText") or "").strip()
        validation = validate_draft_template(raw_template, students)
        if not validation["valid"]:
            return {"ok": False, "error": validation["reason"]}

        recipient_filter = args.get("recipientFilter") if args.get("recipientFilter") in ALLOWED_FILTERS else "all"
        target_rolls = []
        if recipient_filter == "custom_rolls" and isinstance(args.get("targetRolls"), list):
            for r in args["targetRolls"]:
                res = is_roll_owned_by_ranges(str(r), ranges)
                if res["valid"] and res["owned"]:
                    target_rolls.append(res["normalized"])

        final_template = ensure_identity_prefix(raw_template, proctor)
        with db:
            cur = db.execute(
                """
                INSERT INTO message_drafts (proctor_id, title, template_text, status, recipient_filter, target_rolls_json)
                VALUES (?, ?, ?, 'draft', ?, ?)
                """,
                (proctor["id"], title, final_template, recipient_filter, json.dumps(target_rolls)),
            )
            draft_id = cur.lastrowid
            db.execute(
                "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
                (proctor["id"], "MESSAGE_DRAFT_CREATED", json.dumps({"draftId": draft_id, "source": "agent", "recipientFilter": recipient_filter})),
            )

        draft = db.execute("SELECT * FROM message_drafts WHERE id = ? AND proctor_id = ?", (draft_id, proctor["id"])).fetchone()
        return {"ok": True, "draft": draft}

    if tool_name == "create_poll_draft":
        poll_check = validate_poll_draft(args.get("question"), args.get("options"))
        if not poll_check["valid"]:
            return {"ok": False, "error": poll_check["reason"]}

        flt = args.get("recipientFilter")
        recipient_filter = flt if (flt in ALLOWED_FILTERS and flt != "custom_rolls") else "all"

        with db:
            cur = db.execute(
                """
                INSERT INTO polls (proctor_id, question, options_json, status, recipient_filter)
                VALUES (?, ?, ?, 'draft', ?)
                """,
                (proctor["id"], poll_check["question"], json.dumps(poll_check["options"]), recipient_filter),
            )
            poll_id = cur.lastrowid
            db.execute(
                "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
                (proctor["id"], "POLL_DRAFT_CREATED", json.dumps({"pollId": poll_id, "source": "agent", "optionCount": len(poll_check["options"])})),
            )

        poll = db.execute("SELECT * FROM polls WHERE id = ? AND proctor_id = ?", (poll_id, proctor["id"])).fetchone()
        return {
            "ok": True,
            "poll": {**poll, "options": json.loads(poll["options_json"])},
        }

    return {"ok": False, "error": f'Tool "{tool_name}" is not permitted.'}
