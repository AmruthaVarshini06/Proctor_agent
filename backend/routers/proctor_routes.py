import json
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from ..auth import get_current_proctor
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


@router.post("/ranges", status_code=201)
def add_range(body: RangeBody, request: Request, proctor: dict = Depends(get_current_proctor)):
    db = request.app.state.db
    parsed = parse_roll_range(body.startRoll, body.endRoll)
    if not parsed["valid"]:
        raise HTTPException(status_code=400, detail=parsed["error"])

    existing = db.execute("SELECT * FROM roll_ranges WHERE proctor_id = ?", (proctor["id"],)).fetchall()
    overlap = ranges_overlap(parsed, existing)
    if overlap:
        raise HTTPException(
            status_code=409,
            detail=f"Overlaps existing range {format_roll_number(overlap['prefix'], overlap['start_serial'])}–{format_roll_number(overlap['prefix'], overlap['end_serial'])}.",
        )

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

    others = db.execute(
        "SELECT * FROM roll_ranges WHERE proctor_id = ? AND id != ?",
        (proctor["id"], range_id),
    ).fetchall()
    overlap = ranges_overlap(parsed, others)
    if overlap:
        raise HTTPException(
            status_code=409,
            detail=f"Overlaps existing range {format_roll_number(overlap['prefix'], overlap['start_serial'])}–{format_roll_number(overlap['prefix'], overlap['end_serial'])}.",
        )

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
