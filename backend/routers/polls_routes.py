import csv
import io
import json
import re
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel
from ..auth import get_current_proctor
from ..lib.agent_tools import get_owned_students_for_proctor
from ..lib.draft_validator import ensure_identity_prefix
from ..lib.message_renderer import (
    compute_approval_hash,
    compute_data_fingerprint,
    filter_students_for_draft,
    scan_batch_for_leaks,
)
from ..lib.phone import mask_phone, validate_parent_phone
from ..lib.poll_replies import record_interactive_poll_reply, record_unmatched_poll_reply
from ..lib.roll_numbers import is_roll_owned_by_ranges
from ..lib.whatsapp import (
    get_missing_whatsapp_credentials_error,
    is_whatsapp_configured,
    send_configured_poll,
)

router = APIRouter(prefix="/api/polls", tags=["polls"])


def _parse_options(options_json: str | None) -> list[str]:
    try:
        parsed = json.loads(options_json or "[]")
        return parsed if isinstance(parsed, list) else []
    except Exception:
        return []


def _sanitize_csv_cell(value) -> str:
    s = str(value if value is not None else "")
    if re.match(r"^[=+\-@\t\r]", s):
        s = f"'{s}"
    return s


class PollApproveBody(BaseModel):
    recipients: list[dict] = []


class PollSendBody(BaseModel):
    contentHash: str = ""
    dataFingerprint: str = ""
    recipients: list[dict] = []


class SimulateReplyBody(BaseModel):
    rollNo: str = ""
    optionIndex: int | str | None = None
    freeText: str | None = None


@router.post("/{poll_id}/preview")
def preview_poll(poll_id: int, request: Request, proctor: dict = Depends(get_current_proctor)):
    db = request.app.state.db
    config = request.app.state.config

    poll = db.execute("SELECT * FROM polls WHERE id = ? AND proctor_id = ?", (poll_id, proctor["id"])).fetchone()
    if not poll:
        raise HTTPException(status_code=404, detail="Poll not found.")
    if poll["status"] == "cancelled":
        raise HTTPException(status_code=400, detail="This poll was cancelled due to a roll range change.")
    if poll["status"] != "draft":
        raise HTTPException(status_code=400, detail=f"Poll #{poll_id} has already been {poll['status']}.")

    options = _parse_options(poll["options_json"])
    rendered_q = ensure_identity_prefix(poll["question"], proctor)
    body_sig = f"{rendered_q} | {' / '.join(options)}"

    students = get_owned_students_for_proctor(db, proctor["id"])["students"]
    matching = filter_students_for_draft(students, poll)
    recipients = []

    for s in matching:
        phone_check = validate_parent_phone(s["parent_phone"])
        eligible = True
        reason = None
        if s["opted_out"]:
            eligible = False
            reason = "Parent opted out (STOP)"
        elif not s["consent_confirmed_at"]:
            eligible = False
            reason = "Parent consent not confirmed"
        elif not phone_check["valid"]:
            eligible = False
            reason = phone_check["reason"]

        recipients.append(
            {
                "studentId": s["id"],
                "rollNo": s["roll_no"],
                "studentName": s["name"],
                "parentName": s["parent_name"],
                "parentPhone": phone_check["normalized"] if phone_check["valid"] else (s["parent_phone"] or ""),
                "eligible": eligible,
                "blockReason": reason,
            }
        )

    eligible_items = [
        {"rollNo": r["rollNo"], "parentPhone": r["parentPhone"], "renderedText": body_sig}
        for r in recipients
        if r["eligible"]
    ]
    return {
        "poll": {
            "id": poll["id"],
            "question": poll["question"],
            "renderedQuestion": rendered_q,
            "options": options,
            "status": poll["status"],
            "recipient_filter": poll["recipient_filter"],
        },
        "interactiveType": "button" if len(options) <= 3 else "list",
        "dryRun": config.dry_run,
        "promptQuestion": "Can I send this poll?",
        "recipients": recipients,
        "eligibleCount": len(eligible_items),
        "blockedCount": len(recipients) - len(eligible_items),
        "contentHash": compute_approval_hash(eligible_items),
        "dataFingerprint": compute_data_fingerprint(matching),
    }


@router.post("/{poll_id}/approve")
def approve_poll(poll_id: int, body: PollApproveBody, request: Request, proctor: dict = Depends(get_current_proctor)):
    db = request.app.state.db
    poll = db.execute("SELECT * FROM polls WHERE id = ? AND proctor_id = ?", (poll_id, proctor["id"])).fetchone()
    if not poll:
        raise HTTPException(status_code=404, detail="Poll not found.")
    if poll["status"] != "draft":
        raise HTTPException(status_code=400, detail=f"Cannot approve a {poll['status']} poll.")
    if not body.recipients:
        raise HTTPException(status_code=400, detail="Select at least one recipient to approve.")

    options = _parse_options(poll["options_json"])
    rendered_q = ensure_identity_prefix(poll["question"], proctor)
    body_sig = f"{rendered_q} | {' / '.join(options)}"

    owned_data = get_owned_students_for_proctor(db, proctor["id"])
    ranges, students = owned_data["ranges"], owned_data["students"]
    student_by_roll = {s["roll_no"]: s for s in students}
    matching = filter_students_for_draft(students, poll)

    validated = []
    seen = set()
    for item in body.recipients:
        own = is_roll_owned_by_ranges(item.get("rollNo"), ranges)
        if not own["valid"] or not own["owned"]:
            raise HTTPException(status_code=403, detail=f"Roll {item.get('rollNo')} is outside your allotted ranges.")
        if own["normalized"] in seen:
            raise HTTPException(status_code=400, detail=f"Duplicate recipient {own['normalized']}.")
        seen.add(own["normalized"])

        student = student_by_roll.get(own["normalized"])
        if not student:
            raise HTTPException(status_code=400, detail=f"Student {own['normalized']} not found.")
        if student["opted_out"]:
            raise HTTPException(status_code=400, detail=f"Parent of {student['roll_no']} has opted out.")
        if not student["consent_confirmed_at"]:
            raise HTTPException(status_code=400, detail=f"Consent missing for {student['roll_no']}.")

        phone_check = validate_parent_phone(student["parent_phone"])
        if not phone_check["valid"]:
            raise HTTPException(status_code=400, detail=f"Invalid phone for {student['roll_no']}.")

        validated.append({"rollNo": student["roll_no"], "parentPhone": phone_check["normalized"], "renderedText": body_sig})

    content_hash = compute_approval_hash(validated)
    data_fp = compute_data_fingerprint(matching)
    with db:
        db.execute("UPDATE polls SET content_hash = ? WHERE id = ? AND proctor_id = ?", (content_hash, poll_id, proctor["id"]))

    return {"contentHash": content_hash, "dataFingerprint": data_fp, "approvedCount": len(validated)}


@router.post("/{poll_id}/send")
def send_poll(poll_id: int, body: PollSendBody, request: Request, proctor: dict = Depends(get_current_proctor)):
    db = request.app.state.db
    config = request.app.state.config
    whatsapp_opts = getattr(request.app.state, "whatsapp_options", {})

    submitted_hash = body.contentHash.strip()
    submitted_fp = body.dataFingerprint.strip()
    if not submitted_hash or not submitted_fp:
        raise HTTPException(status_code=400, detail="Preview and approval are required before sending a poll.")
    if not body.recipients:
        raise HTTPException(status_code=400, detail="At least one eligible recipient is required.")

    poll = db.execute("SELECT * FROM polls WHERE id = ? AND proctor_id = ?", (poll_id, proctor["id"])).fetchone()
    if not poll:
        raise HTTPException(status_code=404, detail="Poll not found.")
    if poll["status"] == "cancelled":
        raise HTTPException(status_code=400, detail="This poll was cancelled due to a roll range change.")

    options = _parse_options(poll["options_json"])
    rendered_q = ensure_identity_prefix(poll["question"], proctor)
    body_sig = f"{rendered_q} | {' / '.join(options)}"

    if poll["status"] in ("sent", "closed") and poll["content_hash"] == submitted_hash:
        existing_rec = [
            {**{k: v for k, v in r.items() if k != "parent_phone"}, "parent_phone_masked": mask_phone(r["parent_phone"])}
            for r in db.execute(
                "SELECT id, roll_no, parent_phone, send_status, whatsapp_message_id, error_message FROM poll_recipients WHERE poll_id = ? AND proctor_id = ? ORDER BY roll_no ASC",
                (poll_id, proctor["id"]),
            ).fetchall()
        ]
        return {"ok": True, "deduplicated": True, "pollId": poll_id, "recipients": existing_rec}

    if poll["status"] != "draft":
        raise HTTPException(status_code=400, detail=f"Poll #{poll_id} is already {poll['status']}.")

    owned_data = get_owned_students_for_proctor(db, proctor["id"])
    ranges, students = owned_data["ranges"], owned_data["students"]
    student_by_roll = {s["roll_no"]: s for s in students}
    matching = filter_students_for_draft(students, poll)

    if compute_data_fingerprint(matching) != submitted_fp:
        return JSONResponse(status_code=409, content={"error": "Student data changed after poll preview. Refresh preview and approve again.", "requiresReapproval": True})

    final_items = []
    seen = set()
    for item in body.recipients:
        own = is_roll_owned_by_ranges(item.get("rollNo"), ranges)
        if not own["valid"] or not own["owned"]:
            raise HTTPException(status_code=403, detail=f"Roll {item.get('rollNo')} is outside your allotted ranges.")
        if own["normalized"] in seen:
            raise HTTPException(status_code=400, detail=f"Duplicate recipient {own['normalized']}.")
        seen.add(own["normalized"])

        student = student_by_roll.get(own["normalized"])
        if not student:
            raise HTTPException(status_code=400, detail=f"Student {own['normalized']} no longer exists.")
        if student["opted_out"]:
            raise HTTPException(status_code=400, detail=f"Parent of {student['roll_no']} is opted out.")
        if not student["consent_confirmed_at"]:
            raise HTTPException(status_code=400, detail=f"Parent consent missing for {student['roll_no']}.")

        phone_check = validate_parent_phone(student["parent_phone"])
        if not phone_check["valid"]:
            raise HTTPException(status_code=400, detail=f"Invalid parent phone for {student['roll_no']}.")

        final_items.append(
            {"studentId": student["id"], "rollNo": student["roll_no"], "parentPhone": phone_check["normalized"], "renderedText": body_sig}
        )

    recomputed = compute_approval_hash(final_items)
    if recomputed != submitted_hash:
        return JSONResponse(status_code=409, content={"error": "Poll recipients changed after preview. Approve updated preview before sending.", "requiresReapproval": True})

    external_students = db.execute("SELECT roll_no, name, parent_phone FROM students WHERE proctor_id != ?", (proctor["id"],)).fetchall()
    leak_res = scan_batch_for_leaks(final_items, students, proctor, external_students)
    if not leak_res["clean"]:
        with db:
            db.execute(
                "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
                (proctor["id"], "LEAK_SCANNER_BLOCKED", json.dumps({"pollId": poll_id, "leakCount": len(leak_res["leaks"]), "affectedRolls": [l["targetRollNo"] for l in leak_res["leaks"]]})),
            )
        return JSONResponse(
            status_code=422,
            content={"error": "Leak scanner blocked this poll because the text contained another student's details.", "leaks": leak_res["leaks"]},
        )

    if config.dry_run:
        with db:
            for item in final_items:
                idem = f"poll:{poll_id}:proctor:{proctor['id']}:hash:{recomputed}:roll:{item['rollNo']}"
                db.execute(
                    "INSERT INTO poll_recipients (poll_id, proctor_id, student_id, roll_no, parent_phone, idempotency_key, send_status) VALUES (?, ?, ?, ?, ?, ?, 'dry_run_sent')",
                    (poll_id, proctor["id"], item["studentId"], item["rollNo"], item["parentPhone"], idem),
                )
            db.execute(
                "UPDATE polls SET status = 'sent', dry_run = 1, content_hash = ? WHERE id = ? AND proctor_id = ?",
                (recomputed, poll_id, proctor["id"]),
            )
            db.execute(
                "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
                (proctor["id"], "POLL_SENT_DRY_RUN", json.dumps({"pollId": poll_id, "recipientCount": len(final_items), "interactiveType": "button" if len(options) <= 3 else "list"})),
            )

        created = [
            {**{k: v for k, v in r.items() if k != "parent_phone"}, "parent_phone_masked": mask_phone(r["parent_phone"])}
            for r in db.execute(
                "SELECT id, roll_no, parent_phone, send_status, whatsapp_message_id, error_message FROM poll_recipients WHERE poll_id = ? AND proctor_id = ? ORDER BY roll_no ASC",
                (poll_id, proctor["id"]),
            ).fetchall()
        ]
        return JSONResponse(status_code=201, content={"ok": True, "deduplicated": False, "pollId": poll_id, "dryRun": True, "recipients": created})

    if not is_whatsapp_configured(config):
        raise HTTPException(status_code=503, detail=get_missing_whatsapp_credentials_error(config))

    reserved = []
    with db:
        for item in final_items:
            idem = f"poll:{poll_id}:proctor:{proctor['id']}:hash:{recomputed}:roll:{item['rollNo']}"
            cur = db.execute(
                "INSERT INTO poll_recipients (poll_id, proctor_id, student_id, roll_no, parent_phone, idempotency_key, send_status) VALUES (?, ?, ?, ?, ?, ?, 'pending')",
                (poll_id, proctor["id"], item["studentId"], item["rollNo"], item["parentPhone"], idem),
            )
            reserved.append({"pollRecipientId": cur.lastrowid, **item})
        db.execute(
            "UPDATE polls SET status = 'sent', dry_run = 0, content_hash = ? WHERE id = ? AND proctor_id = ?",
            (recomputed, poll_id, proctor["id"]),
        )

    accepted = 0
    failed = 0
    for row in reserved:
        fresh_students = get_owned_students_for_proctor(db, proctor["id"])["students"]
        fresh_s = next((s for s in fresh_students if s["roll_no"] == row["rollNo"]), None)
        fresh_p = validate_parent_phone(fresh_s["parent_phone"]) if fresh_s else {"valid": False}
        if not fresh_s or fresh_s["opted_out"] or not fresh_s["consent_confirmed_at"] or not fresh_p["valid"]:
            with db:
                db.execute(
                    "UPDATE poll_recipients SET send_status = 'failed', error_message = 'Blocked during pre-send recheck.', updated_at = datetime('now') WHERE id = ? AND proctor_id = ?",
                    (row["pollRecipientId"], proctor["id"]),
                )
            failed += 1
            continue

        outcome = send_configured_poll(
            config=config,
            to=fresh_p["normalized"],
            poll_recipient_id=row["pollRecipientId"],
            body_text=rendered_q,
            options=options,
            post_fn=whatsapp_opts.get("post_fn"),
        )
        with db:
            if outcome["ok"]:
                db.execute(
                    "UPDATE poll_recipients SET send_status = 'accepted', whatsapp_message_id = ?, error_message = '', updated_at = datetime('now') WHERE id = ? AND proctor_id = ?",
                    (outcome["messageId"], row["pollRecipientId"], proctor["id"]),
                )
                accepted += 1
            else:
                db.execute(
                    "UPDATE poll_recipients SET send_status = 'failed', error_message = ?, updated_at = datetime('now') WHERE id = ? AND proctor_id = ?",
                    (outcome["errorMessage"], row["pollRecipientId"], proctor["id"]),
                )
                failed += 1

    with db:
        db.execute(
            "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
            (proctor["id"], "POLL_SENT_LIVE", json.dumps({"pollId": poll_id, "acceptedCount": accepted, "failedCount": failed, "interactiveType": "button" if len(options) <= 3 else "list"})),
        )

    created = [
        {**{k: v for k, v in r.items() if k != "parent_phone"}, "parent_phone_masked": mask_phone(r["parent_phone"])}
        for r in db.execute(
            "SELECT id, roll_no, parent_phone, send_status, whatsapp_message_id, error_message FROM poll_recipients WHERE poll_id = ? AND proctor_id = ? ORDER BY roll_no ASC",
            (poll_id, proctor["id"]),
        ).fetchall()
    ]
    return JSONResponse(status_code=201, content={"ok": True, "deduplicated": False, "pollId": poll_id, "dryRun": False, "recipients": created})


@router.post("/{poll_id}/close")
def close_poll(poll_id: int, request: Request, proctor: dict = Depends(get_current_proctor)):
    db = request.app.state.db
    poll = db.execute("SELECT * FROM polls WHERE id = ? AND proctor_id = ?", (poll_id, proctor["id"])).fetchone()
    if not poll:
        raise HTTPException(status_code=404, detail="Poll not found.")
    if poll["status"] not in ("sent", "closed"):
        raise HTTPException(status_code=400, detail="Only sent polls can be closed.")

    if poll["status"] == "sent":
        with db:
            db.execute("UPDATE polls SET status = 'closed', closed_at = datetime('now') WHERE id = ? AND proctor_id = ?", (poll_id, proctor["id"]))
            db.execute("INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)", (proctor["id"], "POLL_CLOSED", json.dumps({"pollId": poll_id})))

    updated = db.execute("SELECT * FROM polls WHERE id = ? AND proctor_id = ?", (poll_id, proctor["id"])).fetchone()
    return {"ok": True, "poll": {**updated, "options": _parse_options(updated["options_json"])}}


@router.get("/{poll_id}/results")
def poll_results(poll_id: int, request: Request, proctor: dict = Depends(get_current_proctor)):
    db = request.app.state.db
    poll = db.execute("SELECT * FROM polls WHERE id = ? AND proctor_id = ?", (poll_id, proctor["id"])).fetchone()
    if not poll:
        raise HTTPException(status_code=404, detail="Poll not found.")

    options = _parse_options(poll["options_json"])
    rows = db.execute(
        """
        SELECT pr.*, s.name AS student_name, s.parent_name AS parent_name
        FROM poll_recipients pr
        LEFT JOIN students s ON s.id = pr.student_id AND s.proctor_id = pr.proctor_id
        WHERE pr.poll_id = ? AND pr.proctor_id = ?
        ORDER BY pr.roll_no ASC
        """,
        (poll_id, proctor["id"]),
    ).fetchall()

    option_counts = [
        {"index": i, "label": label, "totalCount": 0, "onTimeCount": 0, "lateCount": 0}
        for i, label in enumerate(options)
    ]

    responded = 0
    late = 0
    failed = 0
    recipients = []

    for r in rows:
        try:
            hist = json.loads(r["answer_history_json"] or "[]")
        except Exception:
            hist = []

        if r["send_status"] == "failed":
            failed += 1

        idx = r["latest_answer_index"]
        if idx is not None:
            responded += 1
            if r["late_after_close"]:
                late += 1
            if 0 <= idx < len(option_counts):
                option_counts[idx]["totalCount"] += 1
                if r["late_after_close"]:
                    option_counts[idx]["lateCount"] += 1
                else:
                    option_counts[idx]["onTimeCount"] += 1

        recipients.append(
            {
                "id": r["id"],
                "roll_no": r["roll_no"],
                "student_name": r["student_name"] or "",
                "parent_name": r["parent_name"] or "",
                "parent_phone_masked": mask_phone(r["parent_phone"]),
                "send_status": r["send_status"],
                "error_message": r["error_message"],
                "latest_answer_index": idx,
                "latest_answer_text": r["latest_answer_text"],
                "answered_at": r["answered_at"],
                "late_after_close": bool(r["late_after_close"]),
                "answer_history": hist,
            }
        )

    unmatched = [
        {**{k: v for k, v in u.items() if k != "parent_phone"}, "parent_phone_masked": mask_phone(u["parent_phone"])}
        for u in db.execute(
            "SELECT id, roll_no, parent_phone, reply_text, created_at FROM poll_unmatched_replies WHERE poll_id = ? AND proctor_id = ? ORDER BY id DESC",
            (poll_id, proctor["id"]),
        ).fetchall()
    ]

    return {
        "poll": {
            "id": poll["id"],
            "question": poll["question"],
            "options": options,
            "status": poll["status"],
            "dry_run": bool(poll["dry_run"]),
            "created_at": poll["created_at"],
            "closed_at": poll["closed_at"],
        },
        "summary": {
            "totalSent": len(rows),
            "respondedCount": responded,
            "pendingCount": max(0, len(rows) - responded - failed),
            "lateCount": late,
            "failedCount": failed,
        },
        "optionCounts": option_counts,
        "recipients": recipients,
        "unmatchedReplies": unmatched,
    }


@router.get("/{poll_id}/export.csv")
def export_poll_csv(poll_id: int, request: Request, proctor: dict = Depends(get_current_proctor)):
    db = request.app.state.db
    poll = db.execute("SELECT id, question, status FROM polls WHERE id = ? AND proctor_id = ?", (poll_id, proctor["id"])).fetchone()
    if not poll:
        raise HTTPException(status_code=404, detail="Poll not found.")

    rows = db.execute(
        """
        SELECT pr.*, s.name AS student_name, s.parent_name AS parent_name
        FROM poll_recipients pr
        LEFT JOIN students s ON s.id = pr.student_id AND s.proctor_id = pr.proctor_id
        WHERE pr.poll_id = ? AND pr.proctor_id = ?
        ORDER BY pr.roll_no ASC
        """,
        (poll_id, proctor["id"]),
    ).fetchall()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        ["Roll No", "Student Name", "Parent Name", "Masked Phone", "Send Status", "Latest Answer", "Answered At", "Late After Close", "Answer History Count"]
    )
    for r in rows:
        try:
            hist = json.loads(r["answer_history_json"] or "[]")
            hist_len = len(hist) if isinstance(hist, list) else 0
        except Exception:
            hist_len = 0
        writer.writerow(
            [
                _sanitize_csv_cell(r["roll_no"]),
                _sanitize_csv_cell(r["student_name"] or ""),
                _sanitize_csv_cell(r["parent_name"] or ""),
                _sanitize_csv_cell(mask_phone(r["parent_phone"])),
                _sanitize_csv_cell(r["send_status"]),
                _sanitize_csv_cell(r["latest_answer_text"] or ""),
                _sanitize_csv_cell(r["answered_at"] or ""),
                "Yes" if r["late_after_close"] else "No",
                str(hist_len),
            ]
        )

    return PlainTextResponse(
        content=buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="poll-{poll_id}-results.csv"'},
    )


@router.post("/{poll_id}/simulate-reply")
def simulate_reply(poll_id: int, body: SimulateReplyBody, request: Request, proctor: dict = Depends(get_current_proctor)):
    db = request.app.state.db
    config = request.app.state.config
    if not config.dry_run:
        raise HTTPException(status_code=400, detail="Simulate parent reply is only available when DRY_RUN=true.")

    roll_no = body.rollNo.strip().upper()
    if not roll_no:
        raise HTTPException(status_code=400, detail="Valid pollId and rollNo are required.")

    poll = db.execute("SELECT * FROM polls WHERE id = ? AND proctor_id = ?", (poll_id, proctor["id"])).fetchone()
    if not poll:
        raise HTTPException(status_code=404, detail="Poll not found.")
    if poll["status"] not in ("sent", "closed"):
        raise HTTPException(status_code=400, detail="Send the poll before simulating a parent reply.")

    recipient = db.execute(
        "SELECT * FROM poll_recipients WHERE poll_id = ? AND proctor_id = ? AND roll_no = ?",
        (poll_id, proctor["id"], roll_no),
    ).fetchone()
    if not recipient:
        raise HTTPException(status_code=404, detail=f"Roll {roll_no} was not a recipient of this poll.")

    if body.optionIndex is not None and body.optionIndex != "":
        try:
            opt_idx = int(body.optionIndex)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="Invalid optionIndex.")
        with db:
            res = record_interactive_poll_reply(
                db=db, poll_recipient_id=recipient["id"], option_index=opt_idx, source="dry_run_simulation"
            )
        if not res["ok"]:
            raise HTTPException(status_code=400, detail=f"Could not record reply: {res['reason']}")
        return {"ok": True, "type": "interactive", **res}

    free_text = (body.freeText or "").strip()
    if not free_text:
        raise HTTPException(status_code=400, detail="Provide either optionIndex or freeText.")

    with db:
        record_unmatched_poll_reply(
            db=db,
            proctor_id=proctor["id"],
            poll_id=poll["id"],
            student_id=recipient["student_id"],
            roll_no=recipient["roll_no"],
            parent_phone=recipient["parent_phone"],
            reply_text=free_text,
        )
    return {"ok": True, "type": "unmatched", "rollNo": recipient["roll_no"]}
