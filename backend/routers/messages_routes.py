import json
import os
import re
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from ..auth import get_current_proctor
from ..lib.agent_tools import get_owned_students_for_proctor
from ..lib.draft_validator import ensure_identity_prefix, validate_draft_template
from ..lib.gemini import extract_students_from_document_with_gemini, parse_import_attributes_with_gemini
from ..lib.message_renderer import (
    build_preview_recipients,
    compute_approval_hash,
    compute_data_fingerprint,
    filter_students_for_draft,
    scan_batch_for_leaks,
)
from ..lib.phone import mask_phone, validate_parent_phone
from ..lib.roll_numbers import is_roll_owned_by_ranges
from ..lib.table_import import (
    STUDENT_FIELDS,
    SUPPORTED_EXTENSIONS,
    get_mime_type_for_ext,
    is_whole_page_gemini_ext,
    parse_docx_table,
    parse_uploaded_table,
    resolve_column_mappings,
    unpack_zip_entries,
)
from ..lib.whatsapp import (
    get_missing_whatsapp_credentials_error,
    is_whatsapp_configured,
    send_configured_text,
)

router = APIRouter(prefix="/api/messages", tags=["messages"])


def _sanitize_send_row(row: dict) -> dict:
    r = dict(row)
    phone = r.pop("parent_phone", "")
    r.pop("retry_approval_hash", None)
    r["parent_phone_masked"] = mask_phone(phone)
    return r


def _recompute_batch_status(db, batch_id: int) -> str:
    rows = db.execute("SELECT status FROM message_sends WHERE batch_id = ?", (batch_id,)).fetchall()
    failed = sum(1 for r in rows if r["status"] == "failed")
    pending = sum(1 for r in rows if r["status"] == "pending")
    if pending > 0:
        return "sending"
    if failed == 0:
        return "completed"
    if failed < len(rows):
        return "partial_failed"
    return "failed"


class PreviewBody(BaseModel):
    draftId: int = 0
    useTranslated: bool = False
    customTemplateText: str | None = None


class ApproveBody(BaseModel):
    draftId: int = 0
    recipients: list[dict] = []


class SendBody(BaseModel):
    draftId: int = 0
    contentHash: str = ""
    dataFingerprint: str = ""
    recipients: list[dict] = []


class RetryApproveBody(BaseModel):
    renderedText: str | None = None


class RetryBody(BaseModel):
    contentHash: str = ""
    dataFingerprint: str = ""
    renderedText: str = ""


@router.post("/preview")
def preview_message(body: PreviewBody, request: Request, proctor: dict = Depends(get_current_proctor)):
    db = request.app.state.db
    config = request.app.state.config
    if body.draftId <= 0:
        raise HTTPException(status_code=400, detail="Valid draftId is required.")

    draft = db.execute(
        "SELECT * FROM message_drafts WHERE id = ? AND proctor_id = ?",
        (body.draftId, proctor["id"]),
    ).fetchone()
    if not draft:
        raise HTTPException(status_code=404, detail="Message draft not found.")
    if draft["status"] == "cancelled":
        raise HTTPException(status_code=400, detail="This draft was cancelled due to a roll range change.")

    if body.useTranslated and draft.get("translated_text"):
        template_text = draft["translated_text"]
    elif isinstance(body.customTemplateText, str) and body.customTemplateText.strip():
        template_text = body.customTemplateText.strip()
    else:
        template_text = draft["template_text"]

    students = get_owned_students_for_proctor(db, proctor["id"])["students"]
    preview = build_preview_recipients(
        draft=draft, template_text=template_text, owned_students=students, proctor=proctor
    )
    return {
        "draft": {
            "id": draft["id"],
            "title": draft["title"],
            "status": draft["status"],
            "recipient_filter": draft["recipient_filter"],
            "template_text": template_text,
        },
        "dryRun": config.dry_run,
        "promptQuestion": "Can I send this?",
        **preview,
    }


@router.post("/approve")
def approve_message(body: ApproveBody, request: Request, proctor: dict = Depends(get_current_proctor)):
    db = request.app.state.db
    if body.draftId <= 0:
        raise HTTPException(status_code=400, detail="Valid draftId is required.")

    draft = db.execute(
        "SELECT * FROM message_drafts WHERE id = ? AND proctor_id = ?",
        (body.draftId, proctor["id"]),
    ).fetchone()
    if not draft:
        raise HTTPException(status_code=404, detail="Message draft not found.")
    if draft["status"] == "cancelled":
        raise HTTPException(status_code=400, detail="Cannot approve a cancelled draft.")
    if not body.recipients:
        raise HTTPException(status_code=400, detail="Select at least one recipient to approve.")

    owned_data = get_owned_students_for_proctor(db, proctor["id"])
    ranges, students = owned_data["ranges"], owned_data["students"]
    student_by_roll = {s["roll_no"]: s for s in students}
    matching = filter_students_for_draft(students, draft)

    validated = []
    seen = set()
    for item in body.recipients:
        own = is_roll_owned_by_ranges(item.get("rollNo"), ranges)
        if not own["valid"] or not own["owned"]:
            raise HTTPException(status_code=403, detail=f"Roll {item.get('rollNo')} is not owned by you.")
        if own["normalized"] in seen:
            raise HTTPException(status_code=400, detail=f"Duplicate recipient roll number {own['normalized']}.")
        seen.add(own["normalized"])

        student = student_by_roll.get(own["normalized"])
        if not student:
            raise HTTPException(status_code=400, detail=f"Student {own['normalized']} not found.")
        if student["opted_out"]:
            raise HTTPException(status_code=400, detail=f"Student {student['roll_no']}'s parent has opted out.")
        if not student["consent_confirmed_at"]:
            raise HTTPException(status_code=400, detail=f"Consent not confirmed for {student['roll_no']}.")

        phone_check = validate_parent_phone(student["parent_phone"])
        if not phone_check["valid"]:
            raise HTTPException(status_code=400, detail=f"Invalid phone for {student['roll_no']}: {phone_check['reason']}")

        rendered = str(item.get("renderedText") or "").strip()
        if not rendered:
            raise HTTPException(status_code=400, detail=f"Message text cannot be empty for {student['roll_no']}.")

        validated.append({"rollNo": student["roll_no"], "parentPhone": phone_check["normalized"], "renderedText": rendered})

    content_hash = compute_approval_hash(validated)
    data_fp = compute_data_fingerprint(matching)

    with db:
        db.execute(
            "UPDATE message_drafts SET content_hash = ?, status = CASE WHEN status = 'draft' THEN 'approved' ELSE status END, updated_at = datetime('now') WHERE id = ? AND proctor_id = ?",
            (content_hash, body.draftId, proctor["id"]),
        )

    return {"contentHash": content_hash, "dataFingerprint": data_fp, "approvedCount": len(validated)}


@router.post("/send")
def send_message_batch(body: SendBody, request: Request, proctor: dict = Depends(get_current_proctor)):
    db = request.app.state.db
    config = request.app.state.config
    whatsapp_opts = getattr(request.app.state, "whatsapp_options", {})

    submitted_hash = body.contentHash.strip()
    submitted_fp = body.dataFingerprint.strip()
    if body.draftId <= 0 or not submitted_hash or not submitted_fp:
        raise HTTPException(status_code=400, detail="Preview and approval are required before sending.")
    if not body.recipients:
        raise HTTPException(status_code=400, detail="At least one eligible recipient is required.")

    draft = db.execute(
        "SELECT * FROM message_drafts WHERE id = ? AND proctor_id = ?",
        (body.draftId, proctor["id"]),
    ).fetchone()
    if not draft:
        raise HTTPException(status_code=404, detail="Message draft not found.")
    if draft["status"] == "cancelled":
        raise HTTPException(status_code=400, detail="This draft was cancelled due to a roll range change.")

    owned_data = get_owned_students_for_proctor(db, proctor["id"])
    ranges, students = owned_data["ranges"], owned_data["students"]
    student_by_roll = {s["roll_no"]: s for s in students}
    matching = filter_students_for_draft(students, draft)

    if compute_data_fingerprint(matching) != submitted_fp:
        return JSONResponse(
            status_code=409,
            content={"error": "Student data changed after preview. Please run a fresh preview and approve again.", "requiresReapproval": True},
        )

    final_items = []
    seen = set()
    for item in body.recipients:
        own = is_roll_owned_by_ranges(item.get("rollNo"), ranges)
        if not own["valid"] or not own["owned"]:
            raise HTTPException(status_code=403, detail=f"Roll {item.get('rollNo')} is outside your allotted ranges.")
        if own["normalized"] in seen:
            raise HTTPException(status_code=400, detail=f"Duplicate recipient roll number {own['normalized']}.")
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

        rendered = str(item.get("renderedText") or "").strip()
        if not rendered:
            raise HTTPException(status_code=400, detail=f"Message cannot be empty for {student['roll_no']}.")

        final_items.append(
            {
                "studentId": student["id"],
                "rollNo": student["roll_no"],
                "parentPhone": phone_check["normalized"],
                "renderedText": rendered,
            }
        )

    recomputed_hash = compute_approval_hash(final_items)
    if recomputed_hash != submitted_hash:
        return JSONResponse(
            status_code=409,
            content={"error": "Message wording or recipients changed after preview. Please approve the updated preview before sending.", "requiresReapproval": True},
        )

    existing_batch = db.execute(
        "SELECT id, title, status, dry_run, recipient_count, created_at FROM message_batches WHERE proctor_id = ? AND draft_id = ? AND content_hash = ? AND status != 'blocked_leak'",
        (proctor["id"], body.draftId, recomputed_hash),
    ).fetchone()
    if existing_batch:
        existing_sends = [
            _sanitize_send_row(r)
            for r in db.execute(
                "SELECT id, roll_no, parent_phone, rendered_message, whatsapp_message_id, status, error_message, retry_count, created_at, updated_at FROM message_sends WHERE batch_id = ? AND proctor_id = ? ORDER BY roll_no ASC",
                (existing_batch["id"], proctor["id"]),
            ).fetchall()
        ]
        return {
            "ok": True,
            "deduplicated": True,
            "batch": {**existing_batch, "dry_run": bool(existing_batch["dry_run"])},
            "sends": existing_sends,
        }

    external_students = db.execute(
        "SELECT roll_no, name, parent_phone FROM students WHERE proctor_id != ?",
        (proctor["id"],),
    ).fetchall()
    leak_res = scan_batch_for_leaks(final_items, students, proctor, external_students)
    if not leak_res["clean"]:
        with db:
            db.execute(
                "INSERT INTO message_batches (proctor_id, draft_id, title, content_hash, status, dry_run, recipient_count) VALUES (?, ?, ?, ?, 'blocked_leak', ?, ?)",
                (proctor["id"], body.draftId, draft["title"], recomputed_hash, 1 if config.dry_run else 0, len(final_items)),
            )
            db.execute(
                "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
                (
                    proctor["id"],
                    "LEAK_SCANNER_BLOCKED",
                    json.dumps(
                        {
                            "draftId": body.draftId,
                            "leakCount": len(leak_res["leaks"]),
                            "affectedRolls": [l["targetRollNo"] for l in leak_res["leaks"]],
                        }
                    ),
                ),
            )
        return JSONResponse(
            status_code=422,
            content={
                "error": "Leak scanner blocked this entire batch because a rendered message contained another student's details.",
                "leaks": leak_res["leaks"],
            },
        )

    if config.dry_run:
        with db:
            cur = db.execute(
                "INSERT INTO message_batches (proctor_id, draft_id, title, content_hash, status, dry_run, recipient_count) VALUES (?, ?, ?, ?, 'completed', 1, ?)",
                (proctor["id"], body.draftId, draft["title"], recomputed_hash, len(final_items)),
            )
            batch_id = cur.lastrowid
            for item in final_items:
                idem = f"msg:{proctor['id']}:draft:{body.draftId}:hash:{recomputed_hash}:roll:{item['rollNo']}"
                db.execute(
                    """
                    INSERT INTO message_sends (
                      batch_id, proctor_id, student_id, roll_no, parent_phone,
                      rendered_message, idempotency_key, status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'dry_run_sent')
                    """,
                    (batch_id, proctor["id"], item["studentId"], item["rollNo"], item["parentPhone"], item["renderedText"], idem),
                )
            db.execute(
                "UPDATE message_drafts SET status = 'sent', content_hash = ?, updated_at = datetime('now') WHERE id = ? AND proctor_id = ?",
                (recomputed_hash, body.draftId, proctor["id"]),
            )
            db.execute(
                "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
                (
                    proctor["id"],
                    "MESSAGE_BATCH_DRY_RUN",
                    json.dumps(
                        {
                            "batchId": batch_id,
                            "draftId": body.draftId,
                            "recipientCount": len(final_items),
                            "recipients": [{"rollNo": i["rollNo"], "phoneMasked": mask_phone(i["parentPhone"])} for i in final_items],
                        }
                    ),
                ),
            )

        batch = db.execute(
            "SELECT id, title, status, dry_run, recipient_count, created_at FROM message_batches WHERE id = ? AND proctor_id = ?",
            (batch_id, proctor["id"]),
        ).fetchone()
        sends = [
            _sanitize_send_row(r)
            for r in db.execute(
                "SELECT id, roll_no, parent_phone, rendered_message, whatsapp_message_id, status, error_message, retry_count, created_at, updated_at FROM message_sends WHERE batch_id = ? AND proctor_id = ? ORDER BY roll_no ASC",
                (batch_id, proctor["id"]),
            ).fetchall()
        ]
        return JSONResponse(
            status_code=201,
            content={"ok": True, "deduplicated": False, "batch": {**batch, "dry_run": bool(batch["dry_run"])}, "sends": sends},
        )

    if not is_whatsapp_configured(config):
        raise HTTPException(status_code=503, detail=get_missing_whatsapp_credentials_error(config))

    reserved_rows = []
    with db:
        cur = db.execute(
            "INSERT INTO message_batches (proctor_id, draft_id, title, content_hash, status, dry_run, recipient_count) VALUES (?, ?, ?, ?, 'sending', 0, ?)",
            (proctor["id"], body.draftId, draft["title"], recomputed_hash, len(final_items)),
        )
        batch_id = cur.lastrowid
        for item in final_items:
            idem = f"msg:{proctor['id']}:draft:{body.draftId}:hash:{recomputed_hash}:roll:{item['rollNo']}"
            s_cur = db.execute(
                """
                INSERT INTO message_sends (
                  batch_id, proctor_id, student_id, roll_no, parent_phone,
                  rendered_message, idempotency_key, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending')
                """,
                (batch_id, proctor["id"], item["studentId"], item["rollNo"], item["parentPhone"], item["renderedText"], idem),
            )
            reserved_rows.append({"sendId": s_cur.lastrowid, **item})
        db.execute(
            "UPDATE message_drafts SET status = 'sent', content_hash = ?, updated_at = datetime('now') WHERE id = ? AND proctor_id = ?",
            (recomputed_hash, body.draftId, proctor["id"]),
        )

    accepted_count = 0
    failed_count = 0
    for row in reserved_rows:
        fresh_students = get_owned_students_for_proctor(db, proctor["id"])["students"]
        fresh_student = next((s for s in fresh_students if s["roll_no"] == row["rollNo"]), None)
        fresh_phone = validate_parent_phone(fresh_student["parent_phone"]) if fresh_student else {"valid": False}

        if not fresh_student or fresh_student["opted_out"] or not fresh_student["consent_confirmed_at"] or not fresh_phone["valid"]:
            reason = (
                "Roll number no longer owned."
                if not fresh_student
                else ("Parent opted out prior to send." if fresh_student["opted_out"] else ("Consent missing." if not fresh_student["consent_confirmed_at"] else "Invalid parent phone."))
            )
            with db:
                db.execute(
                    "UPDATE message_sends SET status = 'failed', error_message = ?, updated_at = datetime('now') WHERE id = ? AND proctor_id = ?",
                    (reason, row["sendId"], proctor["id"]),
                )
            failed_count += 1
            continue

        outcome = send_configured_text(
            config=config,
            to=fresh_phone["normalized"],
            body=row["renderedText"],
            post_fn=whatsapp_opts.get("post_fn"),
        )
        with db:
            if outcome["ok"]:
                db.execute(
                    "UPDATE message_sends SET status = 'accepted', whatsapp_message_id = ?, error_message = '', updated_at = datetime('now') WHERE id = ? AND proctor_id = ?",
                    (outcome["messageId"], row["sendId"], proctor["id"]),
                )
                accepted_count += 1
            else:
                db.execute(
                    "UPDATE message_sends SET status = 'failed', error_message = ?, updated_at = datetime('now') WHERE id = ? AND proctor_id = ?",
                    (outcome["errorMessage"], row["sendId"], proctor["id"]),
                )
                failed_count += 1

    final_status = "completed" if failed_count == 0 else ("partial_failed" if accepted_count > 0 else "failed")
    with db:
        db.execute(
            "UPDATE message_batches SET status = ? WHERE id = ? AND proctor_id = ?",
            (final_status, batch_id, proctor["id"]),
        )
        db.execute(
            "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
            (
                proctor["id"],
                "MESSAGE_BATCH_LIVE_SENT",
                json.dumps(
                    {
                        "batchId": batch_id,
                        "draftId": body.draftId,
                        "batchStatus": final_status,
                        "acceptedCount": accepted_count,
                        "failedCount": failed_count,
                        "recipients": [{"rollNo": r["rollNo"], "phoneMasked": mask_phone(r["parentPhone"])} for r in reserved_rows],
                    }
                ),
            ),
        )

    batch = db.execute(
        "SELECT id, title, status, dry_run, recipient_count, created_at FROM message_batches WHERE id = ? AND proctor_id = ?",
        (batch_id, proctor["id"]),
    ).fetchone()
    sends = [
        _sanitize_send_row(r)
        for r in db.execute(
            "SELECT id, roll_no, parent_phone, rendered_message, whatsapp_message_id, status, error_message, retry_count, created_at, updated_at FROM message_sends WHERE batch_id = ? AND proctor_id = ? ORDER BY roll_no ASC",
            (batch_id, proctor["id"]),
        ).fetchall()
    ]
    return JSONResponse(
        status_code=201,
        content={"ok": True, "deduplicated": False, "batch": {**batch, "dry_run": bool(batch["dry_run"])}, "sends": sends},
    )


@router.post("/sends/{send_id}/retry-approve")
def retry_approve(send_id: int, body: RetryApproveBody, request: Request, proctor: dict = Depends(get_current_proctor)):
    db = request.app.state.db
    config = request.app.state.config
    send_row = db.execute("SELECT * FROM message_sends WHERE id = ? AND proctor_id = ?", (send_id, proctor["id"])).fetchone()
    if not send_row:
        raise HTTPException(status_code=404, detail="Send record not found.")
    if send_row["status"] != "failed":
        raise HTTPException(status_code=400, detail="Only failed messages can be retried.")
    if send_row["retry_count"] >= 1:
        raise HTTPException(status_code=400, detail="Maximum 1 manual retry per failed recipient has already been used.")

    owned_data = get_owned_students_for_proctor(db, proctor["id"])
    ranges, students = owned_data["ranges"], owned_data["students"]
    own = is_roll_owned_by_ranges(send_row["roll_no"], ranges)
    if not own["valid"] or not own["owned"]:
        raise HTTPException(status_code=403, detail=f"Roll {send_row['roll_no']} is no longer in your allotted ranges.")

    student = next((s for s in students if s["roll_no"] == send_row["roll_no"]), None)
    if not student:
        raise HTTPException(status_code=400, detail=f"Student {send_row['roll_no']} not found.")
    if student["opted_out"]:
        raise HTTPException(status_code=400, detail=f"Parent of {student['roll_no']} has opted out.")
    if not student["consent_confirmed_at"]:
        raise HTTPException(status_code=400, detail=f"Parent consent not confirmed for {student['roll_no']}.")

    phone_check = validate_parent_phone(student["parent_phone"])
    if not phone_check["valid"]:
        raise HTTPException(status_code=400, detail=f"Invalid parent phone for {student['roll_no']}.")

    rendered_text = body.renderedText.strip() if (isinstance(body.renderedText, str) and body.renderedText.strip()) else send_row["rendered_message"]
    content_hash = compute_approval_hash([{"rollNo": student["roll_no"], "parentPhone": phone_check["normalized"], "renderedText": rendered_text}])
    data_fp = compute_data_fingerprint([student])

    with db:
        db.execute(
            "UPDATE message_sends SET retry_approval_hash = ?, updated_at = datetime('now') WHERE id = ? AND proctor_id = ?",
            (content_hash, send_id, proctor["id"]),
        )

    return {
        "sendId": send_id,
        "rollNo": student["roll_no"],
        "studentName": student["name"],
        "parentName": student["parent_name"],
        "parentPhone": phone_check["normalized"],
        "renderedText": rendered_text,
        "contentHash": content_hash,
        "dataFingerprint": data_fp,
        "dryRun": config.dry_run,
        "promptQuestion": "Can I retry sending this message?",
    }


@router.post("/sends/{send_id}/retry")
def retry_send(send_id: int, body: RetryBody, request: Request, proctor: dict = Depends(get_current_proctor)):
    db = request.app.state.db
    config = request.app.state.config
    whatsapp_opts = getattr(request.app.state, "whatsapp_options", {})

    submitted_hash = body.contentHash.strip()
    submitted_fp = body.dataFingerprint.strip()
    rendered_text = body.renderedText.strip()
    if not submitted_hash or not submitted_fp or not rendered_text:
        raise HTTPException(status_code=400, detail="Fresh retry approval is required before retrying.")

    send_row = db.execute("SELECT * FROM message_sends WHERE id = ? AND proctor_id = ?", (send_id, proctor["id"])).fetchone()
    if not send_row:
        raise HTTPException(status_code=404, detail="Send record not found.")
    if send_row["status"] != "failed":
        raise HTTPException(status_code=400, detail="Only failed messages can be retried.")
    if send_row["retry_count"] >= 1:
        raise HTTPException(status_code=400, detail="Maximum 1 manual retry per failed recipient has already been used.")

    owned_data = get_owned_students_for_proctor(db, proctor["id"])
    ranges, students = owned_data["ranges"], owned_data["students"]
    own = is_roll_owned_by_ranges(send_row["roll_no"], ranges)
    if not own["valid"] or not own["owned"]:
        raise HTTPException(status_code=403, detail=f"Roll {send_row['roll_no']} is outside your allotted ranges.")

    student = next((s for s in students if s["roll_no"] == send_row["roll_no"]), None)
    if not student:
        raise HTTPException(status_code=400, detail=f"Student {send_row['roll_no']} not found.")
    if student["opted_out"]:
        raise HTTPException(status_code=400, detail=f"Parent of {student['roll_no']} is opted out.")
    if not student["consent_confirmed_at"]:
        raise HTTPException(status_code=400, detail=f"Parent consent missing for {student['roll_no']}.")

    phone_check = validate_parent_phone(student["parent_phone"])
    if not phone_check["valid"]:
        raise HTTPException(status_code=400, detail=f"Invalid parent phone for {student['roll_no']}.")

    if compute_data_fingerprint([student]) != submitted_fp:
        return JSONResponse(status_code=409, content={"error": "Student data changed after retry preview. Please approve retry again.", "requiresReapproval": True})

    recomputed = compute_approval_hash([{"rollNo": student["roll_no"], "parentPhone": phone_check["normalized"], "renderedText": rendered_text}])
    if recomputed != submitted_hash or send_row["retry_approval_hash"] != recomputed:
        return JSONResponse(status_code=409, content={"error": "Message wording changed or was not approved for retry. Please approve retry again.", "requiresReapproval": True})

    external_students = db.execute("SELECT roll_no, name, parent_phone FROM students WHERE proctor_id != ?", (proctor["id"],)).fetchall()
    leak_res = scan_batch_for_leaks(
        [{"rollNo": student["roll_no"], "parentPhone": phone_check["normalized"], "renderedText": rendered_text}],
        students,
        proctor,
        external_students,
    )
    if not leak_res["clean"]:
        with db:
            db.execute(
                "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
                (proctor["id"], "LEAK_SCANNER_BLOCKED", json.dumps({"sendId": send_id, "rollNo": student["roll_no"], "leakCount": len(leak_res["leaks"])})),
            )
        return JSONResponse(
            status_code=422,
            content={"error": "Leak scanner blocked this retry because the message contained another student's details.", "leaks": leak_res["leaks"]},
        )

    if not config.dry_run and not is_whatsapp_configured(config):
        raise HTTPException(status_code=503, detail=get_missing_whatsapp_credentials_error(config))

    with db:
        claimed = db.execute(
            """
            UPDATE message_sends
            SET retry_count = 1, status = 'pending', rendered_message = ?, parent_phone = ?, retry_approval_hash = '', updated_at = datetime('now')
            WHERE id = ? AND proctor_id = ? AND status = 'failed' AND retry_count = 0
            """,
            (rendered_text, phone_check["normalized"], send_id, proctor["id"]),
        ).rowcount
    if claimed != 1:
        raise HTTPException(status_code=409, detail="Retry was already executed or message is no longer failed.")

    if config.dry_run:
        with db:
            db.execute(
                "UPDATE message_sends SET status = 'dry_run_sent', error_message = '', updated_at = datetime('now') WHERE id = ? AND proctor_id = ?",
                (send_id, proctor["id"]),
            )
            db.execute(
                "UPDATE message_batches SET status = ? WHERE id = ? AND proctor_id = ?",
                (_recompute_batch_status(db, send_row["batch_id"]), send_row["batch_id"], proctor["id"]),
            )
            db.execute(
                "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
                (proctor["id"], "MESSAGE_RETRY_DRY_RUN", json.dumps({"sendId": send_id, "batchId": send_row["batch_id"], "rollNo": student["roll_no"], "phoneMasked": mask_phone(phone_check["normalized"])})),
            )
    else:
        outcome = send_configured_text(
            config=config,
            to=phone_check["normalized"],
            body=rendered_text,
            post_fn=whatsapp_opts.get("post_fn"),
        )
        with db:
            if outcome["ok"]:
                db.execute(
                    "UPDATE message_sends SET status = 'accepted', whatsapp_message_id = ?, error_message = '', updated_at = datetime('now') WHERE id = ? AND proctor_id = ?",
                    (outcome["messageId"], send_id, proctor["id"]),
                )
            else:
                db.execute(
                    "UPDATE message_sends SET status = 'failed', error_message = ?, updated_at = datetime('now') WHERE id = ? AND proctor_id = ?",
                    (outcome["errorMessage"], send_id, proctor["id"]),
                )
            db.execute(
                "UPDATE message_batches SET status = ? WHERE id = ? AND proctor_id = ?",
                (_recompute_batch_status(db, send_row["batch_id"]), send_row["batch_id"], proctor["id"]),
            )
            db.execute(
                "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
                (proctor["id"], "MESSAGE_RETRY_LIVE", json.dumps({"sendId": send_id, "batchId": send_row["batch_id"], "rollNo": student["roll_no"], "ok": outcome["ok"], "phoneMasked": mask_phone(phone_check["normalized"])})),
            )

    updated_send = db.execute(
        "SELECT id, batch_id, roll_no, parent_phone, rendered_message, whatsapp_message_id, status, error_message, retry_count, created_at, updated_at FROM message_sends WHERE id = ? AND proctor_id = ?",
        (send_id, proctor["id"]),
    ).fetchone()
    return {"ok": updated_send["status"] != "failed", "send": _sanitize_send_row(updated_send)}


@router.get("/batches")
def list_batches(request: Request, proctor: dict = Depends(get_current_proctor)):
    db = request.app.state.db
    batches = db.execute(
        "SELECT id, draft_id, title, status, dry_run, recipient_count, created_at FROM message_batches WHERE proctor_id = ? ORDER BY id DESC LIMIT 20",
        (proctor["id"],),
    ).fetchall()
    enriched = []
    for b in batches:
        sends = [
            _sanitize_send_row(s)
            for s in db.execute(
                "SELECT id, roll_no, parent_phone, rendered_message, whatsapp_message_id, status, error_message, retry_count, created_at, updated_at FROM message_sends WHERE batch_id = ? AND proctor_id = ? ORDER BY roll_no ASC",
                (b["id"], proctor["id"]),
            ).fetchall()
        ]
        enriched.append({**b, "dry_run": bool(b["dry_run"]), "sends": sends})
    return {"draft": draft, "batches": []} if False else {"batches": enriched}


FIELD_LABELS = {f["key"]: f["label"] for f in STUDENT_FIELDS}
ATTR_TO_PLACEHOLDER = {
    "name": ("Student", "{student_name}"),
    "mid1_marks": ("Mid-1 Marks", "{mid1_marks}"),
    "mid2_marks": ("Mid-2 Marks", "{mid2_marks}"),
    "semester_results": ("Semester Results", "{semester_results}"),
    "attendance": ("Attendance", "{attendance}"),
    "fee_due": ("Fee Due", "{fee_due}"),
    "course_reg_status": ("Course Reg", "{course_reg_status}"),
}


def _filter_records_by_instruction(records: list[dict], selected_fields: list[str], instruction: str) -> list[dict]:
    m = re.search(
        r"\b(?:whose|where|with)\s+(?:[a-z0-9_\s-]+?)\s+(?:is|=|equals)\s+['\"]?([a-z0-9_\-./]+)['\"]?",
        instruction,
        re.IGNORECASE,
    )
    if not m:
        return records
    target_val = m.group(1).strip().lower()
    check_fields = [f for f in selected_fields if f not in ("roll_no", "name", "parent_name", "parent_phone")]
    if not check_fields:
        check_fields = [k for k in ATTR_TO_PLACEHOLDER if k != "name"]
    return [
        r
        for r in records
        if any(str(r.get(f) or "").strip().lower() == target_val for f in check_fields)
    ]


@router.post("/from-file")
async def create_messages_from_file(
    request: Request,
    file: UploadFile = File(...),
    instruction: str = Form(default=""),
    title: str = Form(default=""),
    acknowledgedWholePageUpload: str = Form(default="false"),
    proctor: dict = Depends(get_current_proctor),
):
    db = request.app.state.db
    config = request.app.state.config
    gemini_opts = getattr(request.app.state, "gemini_options", {})

    clean_instruction = instruction.strip()
    if not clean_instruction:
        raise HTTPException(status_code=400, detail="Tell the assistant which attributes from the file to send to parents.")

    filename = str(file.filename or "upload").strip()
    ext = os.path.splitext(filename)[1].lower()
    allowed_exts = {*SUPPORTED_EXTENSIONS, ".zip"}
    if ext not in allowed_exts:
        raise HTTPException(
            status_code=400,
            detail="Unsupported file format. Accepted: .csv, .xlsx, .docx, .pdf, .png, .jpg, .jpeg, .webp, .zip.",
        )

    buf = await file.read()
    if len(buf) > 10 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File exceeds 10 MB limit.")

    proctor_ranges = db.execute(
        "SELECT id, prefix, start_serial, end_serial FROM roll_ranges WHERE proctor_id = ?",
        (proctor["id"],),
    ).fetchall()
    if not proctor_ranges:
        raise HTTPException(status_code=400, detail="Configure at least one roll range first.")

    expanded = []
    if ext == ".zip":
        try:
            unpacked = unpack_zip_entries(buf)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        expanded = unpacked["supportedFiles"]
    else:
        expanded = [{"originalname": filename, "ext": ext, "buffer": buf}]

    ack_whole = str(acknowledgedWholePageUpload).lower() == "true"
    if any(is_whole_page_gemini_ext(item["ext"]) for item in expanded) and not ack_whole:
        raise HTTPException(status_code=400, detail="Confirm authorization before uploading PDF or image files.")

    # Parse all rows and collect headers
    all_headers: list[str] = []
    extracted_records: list[dict] = []
    excluded_count = 0

    for item in expanded:
        if is_whole_page_gemini_ext(item["ext"]):
            ai_res = extract_students_from_document_with_gemini(
                buffer=item["buffer"],
                mime_type=get_mime_type_for_ext(item["ext"]),
                filename=item["originalname"],
                model=config.gemini_model,
                api_key=config.gemini_api_key,
                **gemini_opts,
            )
            if not ai_res["ok"]:
                raise HTTPException(status_code=400, detail=ai_res.get("error") or "Failed to extract data from file.")
            for row in ai_res["rows"]:
                own = is_roll_owned_by_ranges(row.get("roll_no"), proctor_ranges)
                if not own["valid"] or not own["owned"]:
                    excluded_count += 1
                    continue
                extracted_records.append({**row, "roll_no": own["normalized"]})
        else:
            try:
                parsed = (
                    parse_docx_table(item["buffer"])
                    if item["ext"] == ".docx"
                    else parse_uploaded_table(item["buffer"], item["originalname"])
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc))

            all_headers.extend(parsed["headers"])
            map_res = resolve_column_mappings(
                headers=parsed["headers"],
                rows=parsed["rows"],
                proctor_ranges=proctor_ranges,
                gemini_options={"model": config.gemini_model, "api_key": config.gemini_api_key, **gemini_opts},
            )
            mapping = map_res["mapping"]
            roll_idx = next((int(k) for k, v in mapping.items() if v == "roll_no"), -1)
            if roll_idx < 0:
                raise HTTPException(status_code=400, detail=f'Could not find a Roll Number column in "{item["originalname"]}".')

            for raw_row in parsed["rows"]:
                raw_roll = raw_row[roll_idx] if roll_idx < len(raw_row) else ""
                own = is_roll_owned_by_ranges(raw_roll, proctor_ranges)
                if not own["valid"] or not own["owned"]:
                    excluded_count += 1
                    continue
                rec = {f["key"]: "" for f in STUDENT_FIELDS}
                rec["roll_no"] = own["normalized"]
                for ci, fkey in mapping.items():
                    if fkey != "roll_no":
                        rec[fkey] = str(raw_row[int(ci)] if int(ci) < len(raw_row) else "").strip()
                extracted_records.append(rec)

    if not extracted_records:
        raise HTTPException(status_code=400, detail="No owned student rows were found in the uploaded file.")

    # Resolve which attributes the proctor wants to send
    attr_res = parse_import_attributes_with_gemini(
        instruction=clean_instruction,
        headers=all_headers,
        model=config.gemini_model,
        api_key=config.gemini_api_key,
        **gemini_opts,
    )
    if not attr_res["ok"]:
        raise HTTPException(status_code=400, detail=attr_res.get("error") or "Could not understand requested attributes.")

    selected_fields = attr_res["selectedFields"]
    extracted_records = _filter_records_by_instruction(extracted_records, selected_fields, clean_instruction)
    if not extracted_records:
        raise HTTPException(
            status_code=400,
            detail="No owned student rows in the file matched your filter condition.",
        )

    # Build template placeholders for requested attributes (skipping name since {student_name} is already in the greeting)
    msg_parts = []
    for fkey in selected_fields:
        if fkey in ATTR_TO_PLACEHOLDER and fkey != "name":
            lbl, ph = ATTR_TO_PLACEHOLDER[fkey]
            msg_parts.append(f"{lbl}: {ph}")

    if not msg_parts:
        for fkey, (lbl, ph) in ATTR_TO_PLACEHOLDER.items():
            if fkey != "name" and any(str(r.get(fkey) or "").strip() for r in extracted_records):
                msg_parts.append(f"{lbl}: {ph}")

    if not msg_parts:
        raise HTTPException(status_code=400, detail="Please specify at least one student attribute (like Mid-2 marks, Attendance, or Fee Due) to send.")

    # Merge uploaded attribute values into existing DB student records (without bypassing consent)
    owned_rolls = list(dict.fromkeys(r["roll_no"] for r in extracted_records))
    with db:
        for rec in extracted_records:
            existing = db.execute(
                "SELECT id FROM students WHERE proctor_id = ? AND roll_no = ?",
                (proctor["id"], rec["roll_no"]),
            ).fetchone()
            if existing:
                db.execute(
                    """
                    UPDATE students SET
                      name = CASE WHEN ? != '' THEN ? ELSE name END,
                      parent_name = CASE WHEN ? != '' THEN ? ELSE parent_name END,
                      mid1_marks = CASE WHEN ? != '' THEN ? ELSE mid1_marks END,
                      mid2_marks = CASE WHEN ? != '' THEN ? ELSE mid2_marks END,
                      semester_results = CASE WHEN ? != '' THEN ? ELSE semester_results END,
                      attendance = CASE WHEN ? != '' THEN ? ELSE attendance END,
                      fee_due = CASE WHEN ? != '' THEN ? ELSE fee_due END,
                      course_reg_status = CASE WHEN ? != '' THEN ? ELSE course_reg_status END,
                      updated_at = datetime('now')
                    WHERE id = ? AND proctor_id = ?
                    """,
                    (
                        rec.get("name", ""), rec.get("name", ""),
                        rec.get("parent_name", ""), rec.get("parent_name", ""),
                        rec.get("mid1_marks", ""), rec.get("mid1_marks", ""),
                        rec.get("mid2_marks", ""), rec.get("mid2_marks", ""),
                        rec.get("semester_results", ""), rec.get("semester_results", ""),
                        rec.get("attendance", ""), rec.get("attendance", ""),
                        rec.get("fee_due", ""), rec.get("fee_due", ""),
                        rec.get("course_reg_status", ""), rec.get("course_reg_status", ""),
                        existing["id"], proctor["id"],
                    ),
                )

    students = get_owned_students_for_proctor(db, proctor["id"])["students"]
    target_students = [s for s in students if s["roll_no"] in set(owned_rolls)]
    all_have_parent_name = bool(target_students) and all(str(s.get("parent_name") or "").strip() for s in target_students)
    greeting = "Dear {parent_name}, academic update for {student_name} ({roll_no})" if all_have_parent_name else "Academic update for {student_name} ({roll_no})"
    raw_template = f"{greeting} — {', '.join(msg_parts)}."

    tpl_check = validate_draft_template(raw_template, students)
    if not tpl_check["valid"]:
        raise HTTPException(status_code=400, detail=tpl_check["reason"])

    final_template = ensure_identity_prefix(raw_template, proctor)

    draft_title = title.strip()[:120] or f"Update from {filename[:80]}"
    with db:
        cur = db.execute(
            """
            INSERT INTO message_drafts (proctor_id, title, template_text, status, recipient_filter, target_rolls_json)
            VALUES (?, ?, ?, 'draft', 'custom_rolls', ?)
            """,
            (proctor["id"], draft_title, final_template, json.dumps(owned_rolls)),
        )
        draft_id = cur.lastrowid
        db.execute(
            "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
            (
                proctor["id"],
                "MESSAGE_DRAFT_FROM_FILE",
                json.dumps({"draftId": draft_id, "filename": filename[:80], "selectedFields": selected_fields, "ownedRolls": len(owned_rolls), "excluded": excluded_count}),
            ),
        )

    draft = db.execute("SELECT * FROM message_drafts WHERE id = ? AND proctor_id = ?", (draft_id, proctor["id"])).fetchone()
    preview = build_preview_recipients(
        draft=draft, template_text=final_template, owned_students=students, proctor=proctor
    )

    return {
        "draft": {
            "id": draft["id"],
            "title": draft["title"],
            "status": draft["status"],
            "recipient_filter": draft["recipient_filter"],
            "template_text": final_template,
        },
        "dryRun": config.dry_run,
        "selectedFields": selected_fields,
        "excludedCount": excluded_count,
        "promptQuestion": "Can I send this?",
        **preview,
    }
