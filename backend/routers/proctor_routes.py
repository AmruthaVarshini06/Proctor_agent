import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from ..auth import get_current_proctor
from ..lib.agent_runner import generate_counselling_brief
from ..lib.phone import mask_phone, validate_parent_phone
from ..lib.roll_numbers import (
    format_roll_number,
    is_roll_owned_by_ranges,
    parse_roll_range,
    ranges_overlap,
)

router = APIRouter(prefix="/api/proctor", tags=["proctor"])


class DepartmentBody(BaseModel):
    department: str = ""


class RangeBody(BaseModel):
    startRoll: str = ""
    endRoll: str = ""


class CheckRollBody(BaseModel):
    rollNo: str = ""


class StudentBody(BaseModel):
    rollNo: str = ""
    name: str = ""
    parentName: str = ""
    parentPhone: str = ""
    consentConfirmed: bool = False
    mid1Marks: str = ""
    mid2Marks: str = ""
    semesterResults: str = ""
    attendance: str = ""
    feeDue: str = ""
    courseRegStatus: str = ""


class OptOutBody(BaseModel):
    optedOut: bool = True


class CounsellingNoteBody(BaseModel):
    noteText: str = ""
    followUpDate: str = ""


class ClearAttributeBody(BaseModel):
    field: str = ""
    rollNo: str = ""


def _decorate_range(row: dict) -> dict:
    return {
        "id": row["id"],
        "prefix": row["prefix"],
        "start_serial": row["start_serial"],
        "end_serial": row["end_serial"],
        "start_roll": format_roll_number(row["prefix"], row["start_serial"]),
        "end_roll": format_roll_number(row["prefix"], row["end_serial"]),
        "capacity": row["end_serial"] - row["start_serial"] + 1,
        "created_at": row["created_at"],
    }


def _cancel_unsent(db, proctor_id: int) -> dict:
    c1 = db.execute(
        "UPDATE message_drafts SET status = 'cancelled', updated_at = datetime('now') WHERE proctor_id = ? AND status IN ('draft', 'approved')",
        (proctor_id,),
    ).rowcount
    c2 = db.execute(
        "UPDATE polls SET status = 'cancelled' WHERE proctor_id = ? AND status = 'draft'",
        (proctor_id,),
    ).rowcount
    return {"cancelledDrafts": c1, "cancelledPolls": c2}


@router.put("/department")
def update_department(body: DepartmentBody, request: Request, proctor: dict = Depends(get_current_proctor)):
    db = request.app.state.db
    dept = body.department.strip()
    if len(dept) < 2 or len(dept) > 80:
        raise HTTPException(status_code=400, detail="Department must be between 2 and 80 characters.")

    with db:
        db.execute("UPDATE proctors SET department = ? WHERE id = ?", (dept, proctor["id"]))
        db.execute(
            "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
            (proctor["id"], "DEPARTMENT_UPDATED", json.dumps({"department": dept})),
        )

    updated = db.execute(
        "SELECT id, name, email, department, created_at FROM proctors WHERE id = ?",
        (proctor["id"],),
    ).fetchone()
    return {"proctor": updated}


@router.get("/ranges")
def list_ranges(request: Request, proctor: dict = Depends(get_current_proctor)):
    db = request.app.state.db
    rows = db.execute(
        "SELECT id, proctor_id, prefix, start_serial, end_serial, created_at FROM roll_ranges WHERE proctor_id = ? ORDER BY prefix ASC, start_serial ASC",
        (proctor["id"],),
    ).fetchall()
    unsent_drafts = db.execute(
        "SELECT COUNT(*) AS c FROM message_drafts WHERE proctor_id = ? AND status IN ('draft', 'approved')",
        (proctor["id"],),
    ).fetchone()["c"]
    unsent_polls = db.execute(
        "SELECT COUNT(*) AS c FROM polls WHERE proctor_id = ? AND status = 'draft'",
        (proctor["id"],),
    ).fetchone()["c"]
    return {
        "ranges": [_decorate_range(r) for r in rows],
        "unsentDraftsCount": unsent_drafts,
        "unsentPollsCount": unsent_polls,
    }


def _check_range_conflicts(db, parsed: dict, proctor_id: int, exclude_range_id: int | None = None) -> None:
    if exclude_range_id is None:
        own_ranges = db.execute("SELECT * FROM roll_ranges WHERE proctor_id = ?", (proctor_id,)).fetchall()
    else:
        own_ranges = db.execute(
            "SELECT * FROM roll_ranges WHERE proctor_id = ? AND id != ?",
            (proctor_id, exclude_range_id),
        ).fetchall()
    own_overlap = ranges_overlap(parsed, own_ranges)
    if own_overlap:
        raise HTTPException(
            status_code=409,
            detail=f"Overlaps existing range {format_roll_number(own_overlap['prefix'], own_overlap['start_serial'])}–{format_roll_number(own_overlap['prefix'], own_overlap['end_serial'])}.",
        )

    other_ranges = db.execute(
        """
        SELECT r.*, p.name AS proctor_name
        FROM roll_ranges r
        JOIN proctors p ON p.id = r.proctor_id
        WHERE r.proctor_id != ? AND LOWER(p.email) NOT IN ('harika@adityauniversity.in', 'vikram.nair@adityauniversity.in', 'demo@adityauniversity.in')
        """,
        (proctor_id,),
    ).fetchall()
    other_overlap = ranges_overlap(parsed, other_ranges)
    if other_overlap:
        r_str = f"{format_roll_number(other_overlap['prefix'], other_overlap['start_serial'])}–{format_roll_number(other_overlap['prefix'], other_overlap['end_serial'])}"
        raise HTTPException(
            status_code=409,
            detail=f"Roll range {r_str} is already allotted to another proctor ({other_overlap['proctor_name']}).",
        )


@router.post("/ranges", status_code=201)
def add_range(body: RangeBody, request: Request, proctor: dict = Depends(get_current_proctor)):
    db = request.app.state.db
    parsed = parse_roll_range(body.startRoll, body.endRoll)
    if not parsed["valid"]:
        raise HTTPException(status_code=400, detail=parsed["error"])

    _check_range_conflicts(db, parsed, proctor["id"])

    with db:
        db.execute(
            "INSERT INTO roll_ranges (proctor_id, prefix, start_serial, end_serial) VALUES (?, ?, ?, ?)",
            (proctor["id"], parsed["prefix"], parsed["startSerial"], parsed["endSerial"]),
        )
        cancelled = _cancel_unsent(db, proctor["id"])
        db.execute(
            "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
            (
                proctor["id"],
                "ROLL_RANGE_ADDED",
                json.dumps({"range": f"{parsed['startRoll']}-{parsed['endRoll']}", **cancelled}),
            ),
        )

    rows = db.execute(
        "SELECT id, proctor_id, prefix, start_serial, end_serial, created_at FROM roll_ranges WHERE proctor_id = ? ORDER BY prefix ASC, start_serial ASC",
        (proctor["id"],),
    ).fetchall()
    return {"ranges": [_decorate_range(r) for r in rows], **cancelled}


@router.put("/ranges/{range_id}")
def edit_range(range_id: int, body: RangeBody, request: Request, proctor: dict = Depends(get_current_proctor)):
    db = request.app.state.db
    current = db.execute(
        "SELECT * FROM roll_ranges WHERE id = ? AND proctor_id = ?",
        (range_id, proctor["id"]),
    ).fetchone()
    if not current:
        raise HTTPException(status_code=404, detail="Roll range not found.")

    parsed = parse_roll_range(body.startRoll, body.endRoll)
    if not parsed["valid"]:
        raise HTTPException(status_code=400, detail=parsed["error"])

    _check_range_conflicts(db, parsed, proctor["id"], exclude_range_id=range_id)

    with db:
        db.execute(
            "UPDATE roll_ranges SET prefix = ?, start_serial = ?, end_serial = ? WHERE id = ? AND proctor_id = ?",
            (parsed["prefix"], parsed["startSerial"], parsed["endSerial"], range_id, proctor["id"]),
        )
        cancelled = _cancel_unsent(db, proctor["id"])
        db.execute(
            "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
            (
                proctor["id"],
                "ROLL_RANGE_UPDATED",
                json.dumps(
                    {
                        "rangeId": range_id,
                        "updated": f"{parsed['startRoll']}-{parsed['endRoll']}",
                        **cancelled,
                    }
                ),
            ),
        )

    rows = db.execute(
        "SELECT id, proctor_id, prefix, start_serial, end_serial, created_at FROM roll_ranges WHERE proctor_id = ? ORDER BY prefix ASC, start_serial ASC",
        (proctor["id"],),
    ).fetchall()
    return {"ranges": [_decorate_range(r) for r in rows], **cancelled}


@router.delete("/ranges/{range_id}")
def delete_range(range_id: int, request: Request, proctor: dict = Depends(get_current_proctor)):
    db = request.app.state.db
    current = db.execute(
        "SELECT * FROM roll_ranges WHERE id = ? AND proctor_id = ?",
        (range_id, proctor["id"]),
    ).fetchone()
    if not current:
        raise HTTPException(status_code=404, detail="Roll range not found.")

    with db:
        db.execute("DELETE FROM roll_ranges WHERE id = ? AND proctor_id = ?", (range_id, proctor["id"]))
        cancelled = _cancel_unsent(db, proctor["id"])
        db.execute(
            "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
            (
                proctor["id"],
                "ROLL_RANGE_DELETED",
                json.dumps(
                    {
                        "rangeId": range_id,
                        "removed": f"{format_roll_number(current['prefix'], current['start_serial'])}-{format_roll_number(current['prefix'], current['end_serial'])}",
                        **cancelled,
                    }
                ),
            ),
        )

    rows = db.execute(
        "SELECT id, proctor_id, prefix, start_serial, end_serial, created_at FROM roll_ranges WHERE proctor_id = ? ORDER BY prefix ASC, start_serial ASC",
        (proctor["id"],),
    ).fetchall()
    return {"ranges": [_decorate_range(r) for r in rows], **cancelled}


@router.post("/check-roll")
def check_roll(body: CheckRollBody, request: Request, proctor: dict = Depends(get_current_proctor)):
    db = request.app.state.db
    ranges = db.execute("SELECT * FROM roll_ranges WHERE proctor_id = ?", (proctor["id"],)).fetchall()
    res = is_roll_owned_by_ranges(body.rollNo, ranges)
    return {
        "valid": res["valid"],
        "owned": res["owned"],
        "normalized": res["normalized"],
        "prefix": res.get("prefix"),
        "serial": res.get("serial"),
        "reason": res.get("reason"),
        "matchedRange": _decorate_range(res["matchedRange"]) if res.get("matchedRange") else None,
    }


@router.get("/students")
def list_students(request: Request, proctor: dict = Depends(get_current_proctor)):
    db = request.app.state.db
    ranges = db.execute("SELECT * FROM roll_ranges WHERE proctor_id = ?", (proctor["id"],)).fetchall()
    rows = db.execute(
        """
        SELECT id, roll_no, name, parent_name, parent_phone, consent_confirmed_at, opted_out,
               mid1_marks, mid2_marks, semester_results, attendance, fee_due, course_reg_status, updated_at
        FROM students WHERE proctor_id = ? ORDER BY roll_no ASC
        """,
        (proctor["id"],),
    ).fetchall()

    owned = []
    out_of_range = 0
    for r in rows:
        if is_roll_owned_by_ranges(r["roll_no"], ranges)["owned"]:
            owned.append(
                {
                    "id": r["id"],
                    "roll_no": r["roll_no"],
                    "name": r["name"],
                    "parent_name": r["parent_name"],
                    "parent_phone_masked": mask_phone(r["parent_phone"]),
                    "consent_confirmed_at": r["consent_confirmed_at"],
                    "opted_out": bool(r["opted_out"]),
                    "mid1_marks": r["mid1_marks"],
                    "mid2_marks": r["mid2_marks"],
                    "semester_results": r["semester_results"],
                    "attendance": r["attendance"],
                    "fee_due": r["fee_due"],
                    "course_reg_status": r["course_reg_status"],
                    "updated_at": r["updated_at"],
                }
            )
        else:
            out_of_range += 1

    return {"students": owned, "outOfRangeCount": out_of_range}


@router.post("/students", status_code=201)
def save_student(body: StudentBody, request: Request, proctor: dict = Depends(get_current_proctor)):
    db = request.app.state.db
    ranges = db.execute("SELECT * FROM roll_ranges WHERE proctor_id = ?", (proctor["id"],)).fetchall()
    if not ranges:
        raise HTTPException(status_code=400, detail="Add at least one roll range before adding students.")

    ownership = is_roll_owned_by_ranges(body.rollNo, ranges)
    if not ownership["valid"]:
        raise HTTPException(status_code=400, detail=ownership["reason"])
    if not ownership["owned"]:
        raise HTTPException(status_code=403, detail="Roll number is outside your allotted ranges.")

    name = body.name.strip()[:120]
    if len(name) < 2:
        raise HTTPException(status_code=400, detail="Student name must be at least 2 characters.")

    raw_phone = body.parentPhone.strip()
    normalized_phone = ""
    if raw_phone:
        phone_check = validate_parent_phone(raw_phone)
        if not phone_check["valid"]:
            raise HTTPException(status_code=400, detail=phone_check["reason"])
        if not body.consentConfirmed:
            raise HTTPException(
                status_code=400,
                detail="Confirm that the parent agreed to receive messages before saving a phone number.",
            )
        normalized_phone = phone_check["normalized"]

    with db:
        existing = db.execute(
            "SELECT id, consent_confirmed_at FROM students WHERE proctor_id = ? AND roll_no = ?",
            (proctor["id"], ownership["normalized"]),
        ).fetchone()

        consent_ts = (
            datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            if normalized_phone
            else (existing["consent_confirmed_at"] if existing else None)
        )

        db.execute(
            """
            INSERT INTO students (
              proctor_id, roll_no, name, parent_name, parent_phone, consent_confirmed_at,
              mid1_marks, mid2_marks, semester_results, attendance, fee_due, course_reg_status, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
            ON CONFLICT(proctor_id, roll_no) DO UPDATE SET
              name = excluded.name,
              parent_name = CASE WHEN excluded.parent_name != '' THEN excluded.parent_name ELSE students.parent_name END,
              parent_phone = CASE WHEN excluded.parent_phone != '' THEN excluded.parent_phone ELSE students.parent_phone END,
              consent_confirmed_at = COALESCE(excluded.consent_confirmed_at, students.consent_confirmed_at),
              mid1_marks = CASE WHEN excluded.mid1_marks != '' THEN excluded.mid1_marks ELSE students.mid1_marks END,
              mid2_marks = CASE WHEN excluded.mid2_marks != '' THEN excluded.mid2_marks ELSE students.mid2_marks END,
              semester_results = CASE WHEN excluded.semester_results != '' THEN excluded.semester_results ELSE students.semester_results END,
              attendance = CASE WHEN excluded.attendance != '' THEN excluded.attendance ELSE students.attendance END,
              fee_due = CASE WHEN excluded.fee_due != '' THEN excluded.fee_due ELSE students.fee_due END,
              course_reg_status = CASE WHEN excluded.course_reg_status != '' THEN excluded.course_reg_status ELSE students.course_reg_status END,
              updated_at = datetime('now')
            """,
            (
                proctor["id"],
                ownership["normalized"],
                name,
                body.parentName.strip()[:120],
                normalized_phone,
                consent_ts,
                body.mid1Marks.strip()[:80],
                body.mid2Marks.strip()[:80],
                body.semesterResults.strip()[:80],
                body.attendance.strip()[:80],
                body.feeDue.strip()[:80],
                body.courseRegStatus.strip()[:80],
            ),
        )
        db.execute(
            "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
            (
                proctor["id"],
                "STUDENT_SAVED_MANUAL",
                json.dumps(
                    {
                        "rollNo": ownership["normalized"],
                        "mode": "updated" if existing else "created",
                        "phoneMasked": mask_phone(normalized_phone) if normalized_phone else None,
                    }
                ),
            ),
        )

    return {"ok": True, "rollNo": ownership["normalized"]}


@router.post("/students/{roll_no}/opt-out")
def toggle_opt_out(roll_no: str, body: OptOutBody, request: Request, proctor: dict = Depends(get_current_proctor)):
    db = request.app.state.db
    ranges = db.execute("SELECT * FROM roll_ranges WHERE proctor_id = ?", (proctor["id"],)).fetchall()
    ownership = is_roll_owned_by_ranges(roll_no, ranges)
    if not ownership["valid"] or not ownership["owned"]:
        raise HTTPException(status_code=404, detail="Student not found in your allotted ranges.")

    existing = db.execute(
        "SELECT id, roll_no, parent_phone FROM students WHERE proctor_id = ? AND roll_no = ?",
        (proctor["id"], ownership["normalized"]),
    ).fetchone()
    if not existing:
        raise HTTPException(status_code=404, detail="Student not found.")

    opted_out = 1 if body.optedOut else 0
    with db:
        db.execute(
            "UPDATE students SET opted_out = ?, updated_at = datetime('now') WHERE id = ? AND proctor_id = ?",
            (opted_out, existing["id"], proctor["id"]),
        )
        db.execute(
            "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
            (
                proctor["id"],
                "PARENT_OPT_OUT_UPDATED",
                json.dumps(
                    {
                        "rollNo": existing["roll_no"],
                        "optedOut": bool(opted_out),
                        "phoneMasked": mask_phone(existing["parent_phone"]),
                    }
                ),
            ),
        )

    return {"ok": True, "rollNo": existing["roll_no"], "optedOut": bool(opted_out)}


@router.post("/students/clear-attribute")
def clear_student_attribute(
    body: ClearAttributeBody,
    request: Request,
    proctor: dict = Depends(get_current_proctor),
):
    clearable_fields = {
        "parent_name": "",
        "mid1_marks": "",
        "mid2_marks": "",
        "semester_results": "",
        "attendance": "",
        "fee_due": "",
        "course_reg_status": "",
    }
    col = str(body.field or "").strip()
    if col not in clearable_fields:
        raise HTTPException(
            status_code=400,
            detail="Invalid attribute. Choose parent_name, mid1_marks, mid2_marks, semester_results, attendance, fee_due, or course_reg_status.",
        )

    db = request.app.state.db
    target_roll = str(body.rollNo or "").strip().upper()
    if target_roll:
        ranges = db.execute("SELECT * FROM roll_ranges WHERE proctor_id = ?", (proctor["id"],)).fetchall()
        ownership = is_roll_owned_by_ranges(target_roll, ranges)
        if not ownership["valid"] or not ownership["owned"]:
            raise HTTPException(status_code=404, detail="Student not found in your allotted ranges.")
        target_roll = ownership["normalized"]

    with db:
        if target_roll:
            res = db.execute(
                f"UPDATE students SET {col} = ?, updated_at = datetime('now') WHERE proctor_id = ? AND roll_no = ?",
                (clearable_fields[col], proctor["id"], target_roll),
            )
        else:
            res = db.execute(
                f"UPDATE students SET {col} = ?, updated_at = datetime('now') WHERE proctor_id = ?",
                (clearable_fields[col], proctor["id"]),
            )
        db.execute(
            "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
            (
                proctor["id"],
                "STUDENT_ATTRIBUTE_CLEARED",
                json.dumps({"field": col, "rollNo": target_roll or "ALL", "updated": res.rowcount}),
            ),
        )

    return {"ok": True, "field": col, "rollNo": target_roll or "ALL", "updated": res.rowcount}


@router.get("/students/{roll_no}/timeline")
def student_timeline(roll_no: str, request: Request, proctor: dict = Depends(get_current_proctor)):
    db = request.app.state.db
    ranges = db.execute("SELECT * FROM roll_ranges WHERE proctor_id = ?", (proctor["id"],)).fetchall()
    ownership = is_roll_owned_by_ranges(roll_no, ranges)
    if not ownership["valid"] or not ownership["owned"]:
        raise HTTPException(status_code=404, detail="Student not found in your allotted ranges.")

    student = db.execute(
        "SELECT * FROM students WHERE proctor_id = ? AND roll_no = ?",
        (proctor["id"], ownership["normalized"]),
    ).fetchone()
    if not student:
        raise HTTPException(status_code=404, detail="Student not found.")

    sends = db.execute(
        """
        SELECT ms.id, ms.batch_id, ms.rendered_message, ms.status, ms.error_message,
               ms.retry_count, ms.created_at, ms.updated_at,
               mb.title AS batch_title, mb.dry_run
        FROM message_sends ms
        JOIN message_batches mb ON mb.id = ms.batch_id
        WHERE ms.proctor_id = ? AND ms.student_id = ?
        ORDER BY ms.created_at DESC, ms.id DESC
        """,
        (proctor["id"], student["id"]),
    ).fetchall()

    polls = db.execute(
        """
        SELECT pr.id, pr.poll_id, pr.send_status, pr.error_message,
               pr.latest_answer_text, pr.answered_at, pr.late_after_close,
               pr.answer_history_json, pr.created_at,
               p.question, p.options_json, p.status AS poll_status, p.dry_run
        FROM poll_recipients pr
        JOIN polls p ON p.id = pr.poll_id
        WHERE pr.proctor_id = ? AND pr.student_id = ?
        ORDER BY pr.created_at DESC, pr.id DESC
        """,
        (proctor["id"], student["id"]),
    ).fetchall()

    unmatched = db.execute(
        """
        SELECT id, poll_id, reply_text, created_at
        FROM poll_unmatched_replies
        WHERE proctor_id = ? AND student_id = ?
        ORDER BY created_at DESC, id DESC
        """,
        (proctor["id"], student["id"]),
    ).fetchall()

    timeline: list[dict] = []
    for s in sends:
        timeline.append(
            {
                "timestamp": s["created_at"],
                "kind": "message_sent",
                "title": s["batch_title"] or "Parent Update",
                "status": s["status"],
                "mode": "Safe Mode" if s["dry_run"] else "Live SMS",
                "detail": s["rendered_message"],
                "error": s["error_message"] or "",
            }
        )

    parsed_polls: list[dict] = []
    total_replies = 0
    for p in polls:
        try:
            history = json.loads(p["answer_history_json"] or "[]")
        except Exception:
            history = []
        try:
            options = json.loads(p["options_json"] or "[]")
        except Exception:
            options = []
        total_replies += len(history)
        parsed_polls.append(
            {
                "pollId": p["poll_id"],
                "question": p["question"],
                "options": options,
                "sendStatus": p["send_status"],
                "pollStatus": p["poll_status"],
                "latestAnswer": p["latest_answer_text"] or "",
                "answeredAt": p["answered_at"] or "",
                "lateAfterClose": bool(p["late_after_close"]),
                "history": history,
                "createdAt": p["created_at"],
            }
        )
        timeline.append(
            {
                "timestamp": p["created_at"],
                "kind": "poll_sent",
                "title": f"Poll: {p['question']}",
                "status": p["send_status"],
                "mode": "Safe Mode" if p["dry_run"] else "Live SMS",
                "detail": f"Options: {', '.join(options)}",
                "error": p["error_message"] or "",
            }
        )
        for h in history:
            ts = h.get("answeredAt") or p["answered_at"] or p["created_at"]
            src = str(h.get("source") or "reply").replace("_", " ")
            late_tag = " (Late)" if h.get("lateAfterClose") else ""
            timeline.append(
                {
                    "timestamp": ts,
                    "kind": "parent_reply",
                    "title": f"Parent Response — {p['question']}",
                    "status": f"answered{late_tag}",
                    "mode": src,
                    "detail": f"Selected: {h.get('answerText', '')}",
                    "error": "",
                }
            )

    for u in unmatched:
        total_replies += 1
        timeline.append(
            {
                "timestamp": u["created_at"],
                "kind": "parent_reply",
                "title": "Parent Free-Text Reply",
                "status": "free-text",
                "mode": "SMS / Reply",
                "detail": u["reply_text"],
                "error": "",
            }
        )

    notes = db.execute(
        """
        SELECT id, note_text, follow_up_date, created_at
        FROM counselling_notes
        WHERE proctor_id = ? AND student_id = ?
        ORDER BY created_at DESC, id DESC
        """,
        (proctor["id"], student["id"]),
    ).fetchall()
    counselling_notes_count = 0
    for n in notes:
        note_body = str(n["note_text"] or "")
        if note_body.startswith("[Parent SMS"):
            total_replies += 1
            sms_tag = ""
            detail_txt = note_body
            if note_body.startswith("[Parent SMS | ") and "] " in note_body:
                prefix, detail_txt = note_body.split("] ", 1)
                sms_tag = prefix[len("[Parent SMS | "):].strip()
            elif note_body.startswith("[Parent SMS] "):
                detail_txt = note_body[len("[Parent SMS] "):]
            is_urgent = "urgent" in sms_tag.lower()
            timeline.append(
                {
                    "timestamp": n["created_at"],
                    "kind": "parent_reply",
                    "title": f"Parent SMS Reply · {sms_tag}" if sms_tag else "Parent SMS Reply",
                    "status": "urgent" if is_urgent else "received",
                    "mode": "Incoming SMS",
                    "detail": detail_txt,
                    "error": "",
                }
            )
        else:
            counselling_notes_count += 1
            follow_info = f"Follow-up: {n['follow_up_date']}" if n.get("follow_up_date") else "Counselling Log"
            timeline.append(
                {
                    "timestamp": n["created_at"],
                    "kind": "counselling_note",
                    "title": "Proctor Counselling Remark",
                    "status": "recorded",
                    "mode": follow_info,
                    "detail": note_body,
                    "error": "",
                }
            )

    timeline.sort(key=lambda item: str(item.get("timestamp") or ""), reverse=True)

    safe_student = {
        "id": student["id"],
        "roll_no": student["roll_no"],
        "name": student["name"],
        "parent_name": student["parent_name"],
        "parent_phone_masked": mask_phone(student["parent_phone"]),
        "consent_confirmed_at": student["consent_confirmed_at"],
        "opted_out": bool(student["opted_out"]),
        "mid1_marks": student["mid1_marks"],
        "mid2_marks": student["mid2_marks"],
        "semester_results": student["semester_results"],
        "attendance": student["attendance"],
        "fee_due": student["fee_due"],
        "course_reg_status": student["course_reg_status"],
        "created_at": student["created_at"],
        "updated_at": student["updated_at"],
    }

    return {
        "student": safe_student,
        "summary": {
            "messagesSent": len(sends),
            "pollsSent": len(parsed_polls),
            "parentResponses": total_replies,
            "counsellingNotes": counselling_notes_count,
        },
        "messages": sends,
        "polls": parsed_polls,
        "notes": notes,
        "timeline": timeline,
    }


@router.post("/students/{roll_no}/notes", status_code=201)
def add_counselling_note(
    roll_no: str,
    body: CounsellingNoteBody,
    request: Request,
    proctor: dict = Depends(get_current_proctor),
):
    db = request.app.state.db
    ranges = db.execute("SELECT * FROM roll_ranges WHERE proctor_id = ?", (proctor["id"],)).fetchall()
    ownership = is_roll_owned_by_ranges(roll_no, ranges)
    if not ownership["valid"] or not ownership["owned"]:
        raise HTTPException(status_code=404, detail="Student not found in your allotted ranges.")

    student = db.execute(
        "SELECT id, roll_no FROM students WHERE proctor_id = ? AND roll_no = ?",
        (proctor["id"], ownership["normalized"]),
    ).fetchone()
    if not student:
        raise HTTPException(status_code=404, detail="Student not found.")

    clean_note = (body.noteText or "").strip()[:1000]
    if len(clean_note) < 3:
        raise HTTPException(status_code=400, detail="Counselling remark must be at least 3 characters.")
    follow_up = (body.followUpDate or "").strip()[:40]

    with db:
        note_id = db.execute(
            """
            INSERT INTO counselling_notes (proctor_id, student_id, roll_no, note_text, follow_up_date)
            VALUES (?, ?, ?, ?, ?)
            """,
            (proctor["id"], student["id"], student["roll_no"], clean_note, follow_up),
        ).lastrowid
        db.execute(
            "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
            (
                proctor["id"],
                "COUNSELLING_NOTE_ADDED",
                json.dumps({"rollNo": student["roll_no"], "followUpDate": follow_up}),
            ),
        )

    note = db.execute("SELECT id, note_text, follow_up_date, created_at FROM counselling_notes WHERE id = ?", (note_id,)).fetchone()
    return {"ok": True, "note": note}


@router.post("/timeline/demo-seed")
def seed_timeline_demo(request: Request, proctor: dict = Depends(get_current_proctor)):
    db = request.app.state.db
    ranges = db.execute("SELECT * FROM roll_ranges WHERE proctor_id = ?", (proctor["id"],)).fetchall()
    all_students = db.execute(
        "SELECT * FROM students WHERE proctor_id = ? ORDER BY roll_no ASC",
        (proctor["id"],),
    ).fetchall()
    owned_students = [s for s in all_students if is_roll_owned_by_ranges(s["roll_no"], ranges)["owned"]]
    if not owned_students:
        raise HTTPException(status_code=400, detail="Import or add at least one allotted student first.")

    sample_profiles = [
        ("24/30", "27/30", "92%", "0", "Registered", "Srinivas Rao", 0, "10:00 AM"),
        ("26/30", "28/30", "95%", "0", "Registered", "Lakshmi Devi", 0, "10:00 AM"),
        ("21/30", "23/30", "84%", "2500", "Registered", "Ramesh Babu", 1, "2:00 PM"),
        ("23/30", "25/30", "88%", "0", "Registered", "Venkata Rao", 1, "2:00 PM"),
        ("18/30", "20/30", "74%", "5000", "Pending", "Suresh Kumar", 2, "Need Call"),
        ("25/30", "27/30", "90%", "0", "Registered", "Padma Kumari", 0, "10:00 AM"),
        ("20/30", "22/30", "81%", "1500", "Registered", "Satyanarayana", 1, "2:00 PM"),
        ("22/30", "24/30", "86%", "0", "Registered", "Nageswara Rao", 0, "10:00 AM"),
        ("19/30", "21/30", "78%", "3500", "Pending", "Ameer Basha", 2, "Need Call"),
        ("23/30", "24/30", "85%", "0", "Registered", "Prasad Raju", 1, "2:00 PM"),
    ]
    dept = proctor.get("department") or "Information Technology"
    tag = uuid.uuid4().hex[:8]
    now_iso = datetime.now(timezone.utc).isoformat()

    with db:
        for idx, s in enumerate(owned_students):
            m1, m2, att, fee, reg, pname, _, _ = sample_profiles[idx % len(sample_profiles)]
            db.execute(
                """
                UPDATE students
                SET parent_name = CASE WHEN COALESCE(parent_name, '') = '' THEN ? ELSE parent_name END,
                    mid1_marks = CASE WHEN COALESCE(mid1_marks, '') = '' THEN ? ELSE mid1_marks END,
                    mid2_marks = CASE WHEN COALESCE(mid2_marks, '') = '' THEN ? ELSE mid2_marks END,
                    attendance = CASE WHEN COALESCE(attendance, '') = '' THEN ? ELSE attendance END,
                    fee_due = CASE WHEN COALESCE(fee_due, '') = '' THEN ? ELSE fee_due END,
                    course_reg_status = CASE WHEN COALESCE(course_reg_status, '') = '' THEN ? ELSE course_reg_status END,
                    updated_at = datetime('now')
                WHERE id = ? AND proctor_id = ?
                """,
                (pname, m1, m2, att, fee, reg, s["id"], proctor["id"]),
            )

        b1 = db.execute(
            "INSERT INTO message_batches (proctor_id, draft_id, title, content_hash, status, dry_run, recipient_count) VALUES (?, NULL, ?, ?, 'completed', 0, ?)",
            (proctor["id"], "Mid-2 Marks & Attendance Update", f"demo_{tag}_1", len(owned_students)),
        ).lastrowid
        b2 = db.execute(
            "INSERT INTO message_batches (proctor_id, draft_id, title, content_hash, status, dry_run, recipient_count) VALUES (?, NULL, ?, ?, 'completed', 0, ?)",
            (proctor["id"], "Semester CGPA & Fee Reminder", f"demo_{tag}_2", len(owned_students)),
        ).lastrowid

        poll_opts = ["10:00 AM", "2:00 PM", "Need Call"]
        poll_id = db.execute(
            "INSERT INTO polls (proctor_id, question, options_json, status, recipient_filter, target_rolls_json, content_hash, dry_run) VALUES (?, ?, ?, 'sent', 'all', '[]', ?, 0)",
            (proctor["id"], "Preferred parent-proctor counselling slot this Saturday?", json.dumps(poll_opts), f"demo_poll_{tag}"),
        ).lastrowid

        for idx, s in enumerate(owned_students):
            m1, m2, att, fee, reg, _, opt_idx, opt_txt = sample_profiles[idx % len(sample_profiles)]
            cur_m2 = s["mid2_marks"] or m2
            cur_att = s["attendance"] or att
            cur_sem = s["semester_results"] or "8.20"
            cur_fee = s["fee_due"] or fee
            cur_reg = s["course_reg_status"] or reg

            msg1 = (
                f"From {proctor['name']}, {dept}: Academic update for {s['name']} ({s['roll_no']}) — "
                f"Mid-1: {s['mid1_marks'] or m1}, Mid-2: {cur_m2}, Attendance: {cur_att}."
            )
            msg2 = (
                f"From {proctor['name']}, {dept}: Counselling summary for {s['name']} ({s['roll_no']}) — "
                f"CGPA: {cur_sem}, Fee Due: {cur_fee}, Course Reg: {cur_reg}."
            )
            db.execute(
                """
                INSERT INTO message_sends (batch_id, proctor_id, student_id, roll_no, parent_phone, rendered_message, idempotency_key, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'accepted')
                """,
                (b1, proctor["id"], s["id"], s["roll_no"], s["parent_phone"] or "+919000000000", msg1, f"demo_{tag}_m1_{s['id']}"),
            )
            db.execute(
                """
                INSERT INTO message_sends (batch_id, proctor_id, student_id, roll_no, parent_phone, rendered_message, idempotency_key, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'accepted')
                """,
                (b2, proctor["id"], s["id"], s["roll_no"], s["parent_phone"] or "+919000000000", msg2, f"demo_{tag}_m2_{s['id']}"),
            )

            history = [{"optionIndex": opt_idx, "answerText": opt_txt, "answeredAt": now_iso, "lateAfterClose": False, "source": "sms_reply"}]
            db.execute(
                """
                INSERT INTO poll_recipients (
                    poll_id, proctor_id, student_id, roll_no, parent_phone, idempotency_key,
                    send_status, latest_answer_index, latest_answer_text, answered_at, late_after_close, answer_history_json
                ) VALUES (?, ?, ?, ?, ?, ?, 'accepted', ?, ?, ?, 0, ?)
                """,
                (
                    poll_id,
                    proctor["id"],
                    s["id"],
                    s["roll_no"],
                    s["parent_phone"] or "+919000000000",
                    f"demo_{tag}_p_{s['id']}",
                    opt_idx,
                    opt_txt,
                    now_iso,
                    json.dumps(history),
                ),
            )

    return {"ok": True, "studentsSeeded": len(owned_students)}


@router.get("/audit-logs")
def audit_logs(request: Request, proctor: dict = Depends(get_current_proctor)):
    db = request.app.state.db
    rows = db.execute(
        "SELECT id, action, details_json, created_at FROM audit_logs WHERE proctor_id = ? ORDER BY id DESC LIMIT 50",
        (proctor["id"],),
    ).fetchall()
    logs = []
    for r in rows:
        try:
            details = json.loads(r["details_json"] or "{}")
        except Exception:
            details = {}
        logs.append({"id": r["id"], "action": r["action"], "details": details, "created_at": r["created_at"]})
    return {"logs": logs}


def _parse_num(val) -> float | None:
    m = re.search(r"-?\d+(?:\.\d+)?", str(val or ""))
    return float(m.group(0)) if m else None


@router.post("/students/{roll_no}/counselling-brief")
def counselling_brief(roll_no: str, request: Request, proctor: dict = Depends(get_current_proctor)):
    tl = student_timeline(roll_no, request, proctor)
    brief = generate_counselling_brief(
        proctor=proctor,
        student=tl["student"],
        summary=tl["summary"],
        timeline=tl["timeline"],
    )
    return {"ok": True, "brief": brief}


@router.get("/risk-radar")
def risk_radar(request: Request, proctor: dict = Depends(get_current_proctor)):
    db = request.app.state.db
    ranges = db.execute(
        "SELECT id, prefix, start_serial, end_serial FROM roll_ranges WHERE proctor_id = ?",
        (proctor["id"],),
    ).fetchall()
    all_students = db.execute(
        """
        SELECT id, roll_no, name, mid1_marks, mid2_marks, semester_results,
               attendance, fee_due, course_reg_status
        FROM students
        WHERE proctor_id = ?
        ORDER BY roll_no ASC
        """,
        (proctor["id"],),
    ).fetchall()
    owned_students = [
        s for s in all_students if is_roll_owned_by_ranges(s["roll_no"], ranges)["owned"]
    ]
    owned_by_id = {s["id"]: s for s in owned_students}

    flagged_students = []
    for s in owned_students:
        reasons = []
        att = _parse_num(s["attendance"])
        if att is not None and att < 75.0:
            reasons.append(f"Low Attendance ({s['attendance']})")
        m1 = _parse_num(s["mid1_marks"])
        m2 = _parse_num(s["mid2_marks"])
        if m1 is not None and m2 is not None and m2 < m1:
            reasons.append(f"Marks Drop ({s['mid1_marks']} → {s['mid2_marks']})")
        fee = _parse_num(s["fee_due"])
        if fee is not None and fee > 0:
            reasons.append(f"Fee Due ({s['fee_due']})")
        reg = str(s["course_reg_status"] or "").strip().lower()
        if reg in ("pending", "no", "incomplete", "not registered"):
            reasons.append("Course Reg Pending")
        if reasons:
            flagged_students.append(
                {
                    "rollNo": s["roll_no"],
                    "name": s["name"],
                    "reasons": reasons,
                    "attendance": s["attendance"] or "—",
                }
            )

    notes = db.execute(
        """
        SELECT student_id, roll_no, note_text, follow_up_date, created_at
        FROM counselling_notes
        WHERE proctor_id = ?
        ORDER BY created_at DESC, id DESC
        """,
        (proctor["id"],),
    ).fetchall()

    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    soon_str = (datetime.now(timezone.utc) + timedelta(days=7)).strftime("%Y-%m-%d")
    follow_ups = []
    urgent_replies = []

    for n in notes:
        if n["student_id"] not in owned_by_id:
            continue
        st_name = owned_by_id[n["student_id"]]["name"]
        f_date = str(n["follow_up_date"] or "").strip()
        if f_date and f_date <= soon_str:
            follow_ups.append(
                {
                    "rollNo": n["roll_no"],
                    "name": st_name,
                    "followUpDate": f_date,
                    "overdue": f_date < today_str,
                    "note": str(n["note_text"] or "")[:120],
                }
            )
        txt = str(n["note_text"] or "")
        if txt.startswith("[Parent SMS | Urgent"):
            urgent_replies.append(
                {
                    "rollNo": n["roll_no"],
                    "name": st_name,
                    "timestamp": n["created_at"],
                    "message": txt.split("] ", 1)[-1][:160],
                }
            )

    return {
        "ok": True,
        "flaggedStudents": flagged_students,
        "followUps": follow_ups[:10],
        "urgentReplies": urgent_replies[:10],
        "counts": {
            "flagged": len(flagged_students),
            "followUps": len(follow_ups),
            "urgentReplies": len(urgent_replies),
        },
    }
