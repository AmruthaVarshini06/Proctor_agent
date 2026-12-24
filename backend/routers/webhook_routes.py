import json
import re
from collections import defaultdict
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import PlainTextResponse
from ..auth import SlidingWindowRateLimiter
from ..lib.agent_runner import triage_parent_sms_reply
from ..lib.phone import mask_phone
from ..lib.poll_replies import record_interactive_poll_reply, record_unmatched_poll_reply
from ..lib.whatsapp import (
    classify_whatsapp_error,
    normalize_webhook_phone,
    verify_webhook_signature,
    verify_webhook_token_match,
)

router = APIRouter(prefix="/webhook", tags=["webhook"])
_webhook_limiter = SlidingWindowRateLimiter(max_requests=240, window_seconds=60, message="Webhook rate limit exceeded.")

STATUS_RANK = {"pending": 0, "accepted": 1, "sent": 2, "delivered": 3, "read": 4}
STOP_KEYWORDS = {"STOP", "STOPALL", "UNSUBSCRIBE", "CANCEL", "OPTOUT", "OPT OUT"}
POLL_REPLY_ID_REGEX = re.compile(r"^poll:(\d+):(\d+)$")


def _extract_interactive_id(msg: dict) -> str:
    interactive = msg.get("interactive") or {}
    if isinstance((interactive.get("button_reply") or {}).get("id"), str):
        return interactive["button_reply"]["id"].strip()
    if isinstance((interactive.get("list_reply") or {}).get("id"), str):
        return interactive["list_reply"]["id"].strip()
    return ""


def _extract_incoming_text(msg: dict) -> str:
    if isinstance((msg.get("text") or {}).get("body"), str):
        return msg["text"]["body"].strip()
    if isinstance((msg.get("button") or {}).get("text"), str):
        return msg["button"]["text"].strip()
    interactive = msg.get("interactive") or {}
    if isinstance((interactive.get("button_reply") or {}).get("title"), str):
        return interactive["button_reply"]["title"].strip()
    if isinstance((interactive.get("list_reply") or {}).get("title"), str):
        return interactive["list_reply"]["title"].strip()
    return ""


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


@router.get("")
def verify_webhook(request: Request):
    _webhook_limiter.check(request.client.host if request.client else "local")
    config = request.app.state.config
    mode = request.query_params.get("hub.mode")
    token = request.query_params.get("hub.verify_token")
    challenge = request.query_params.get("hub.challenge")

    if mode == "subscribe" and verify_webhook_token_match(token, config.whatsapp_verify_token) and challenge is not None:
        return PlainTextResponse(content=challenge, status_code=200)
    raise HTTPException(status_code=403, detail="Webhook verification failed.")


@router.post("")
async def receive_webhook(request: Request):
    _webhook_limiter.check(request.client.host if request.client else "local")
    db = request.app.state.db
    config = request.app.state.config

    raw_body = await request.body()
    sig = request.headers.get("x-hub-signature-256")
    if not verify_webhook_signature(raw_body=raw_body, signature_header=sig, app_secret=config.whatsapp_app_secret):
        raise HTTPException(status_code=401, detail="Invalid webhook signature.")

    try:
        payload = json.loads(raw_body.decode("utf-8") or "{}")
    except Exception:
        payload = {}

    entries = payload.get("entry") if isinstance(payload.get("entry"), list) else []
    statuses_processed = 0
    opt_outs_processed = 0
    poll_replies_processed = 0
    unmatched_processed = 0

    with db:
        for entry in entries:
            for change in (entry.get("changes") if isinstance(entry.get("changes"), list) else []):
                val = change.get("value") or {}

                for st in (val.get("statuses") if isinstance(val.get("statuses"), list) else []):
                    wamid = str(st.get("id") or "").strip()
                    next_status = str(st.get("status") or "").strip().lower()
                    if not wamid or (next_status not in STATUS_RANK and next_status != "failed"):
                        continue

                    ev = db.execute(
                        "INSERT OR IGNORE INTO webhook_events (event_key, event_type) VALUES (?, 'status')",
                        (f"status:{wamid}:{next_status}",),
                    )
                    if ev.rowcount == 0:
                        continue

                    send_row = db.execute(
                        "SELECT id, batch_id, proctor_id, roll_no, parent_phone, status FROM message_sends WHERE whatsapp_message_id = ?",
                        (wamid,),
                    ).fetchone()
                    if send_row:
                        if next_status == "failed":
                            first_err = (st.get("errors") or [None])[0]
                            classified = classify_whatsapp_error(first_err)
                            if send_row["status"] != "read":
                                db.execute(
                                    "UPDATE message_sends SET status = 'failed', error_message = ?, updated_at = datetime('now') WHERE id = ?",
                                    (classified["errorMessage"], send_row["id"]),
                                )
                        else:
                            if STATUS_RANK[next_status] > STATUS_RANK.get(send_row["status"], -1):
                                db.execute(
                                    "UPDATE message_sends SET status = ?, error_message = '', updated_at = datetime('now') WHERE id = ?",
                                    (next_status, send_row["id"]),
                                )

                        db.execute(
                            "UPDATE message_batches SET status = ? WHERE id = ?",
                            (_recompute_batch_status(db, send_row["batch_id"]), send_row["batch_id"]),
                        )
                        db.execute(
                            "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
                            (
                                send_row["proctor_id"],
                                "WHATSAPP_STATUS_UPDATED",
                                json.dumps(
                                    {
                                        "batchId": send_row["batch_id"],
                                        "sendId": send_row["id"],
                                        "rollNo": send_row["roll_no"],
                                        "status": next_status,
                                        "phoneMasked": mask_phone(send_row["parent_phone"]),
                                    }
                                ),
                            ),
                        )
                        statuses_processed += 1
                        continue

                    poll_rec = db.execute(
                        "SELECT id, send_status FROM poll_recipients WHERE whatsapp_message_id = ?",
                        (wamid,),
                    ).fetchone()
                    if poll_rec:
                        if next_status == "failed":
                            first_err = (st.get("errors") or [None])[0]
                            classified = classify_whatsapp_error(first_err)
                            if poll_rec["send_status"] != "read":
                                db.execute(
                                    "UPDATE poll_recipients SET send_status = 'failed', error_message = ?, updated_at = datetime('now') WHERE id = ?",
                                    (classified["errorMessage"], poll_rec["id"]),
                                )
                        else:
                            if STATUS_RANK[next_status] > STATUS_RANK.get(poll_rec["send_status"], -1):
                                db.execute(
                                    "UPDATE poll_recipients SET send_status = ?, error_message = '', updated_at = datetime('now') WHERE id = ?",
                                    (next_status, poll_rec["id"]),
                                )
                        statuses_processed += 1

                for msg in (val.get("messages") if isinstance(val.get("messages"), list) else []):
                    msg_id = str(msg.get("id") or "").strip()
                    if msg_id:
                        ev = db.execute(
                            "INSERT OR IGNORE INTO webhook_events (event_key, event_type) VALUES (?, 'message')",
                            (f"msg:{msg_id}",),
                        )
                        if ev.rowcount == 0:
                            continue

                    sender_phone = normalize_webhook_phone(msg.get("from"))
                    text = _extract_incoming_text(msg)
                    norm_text = re.sub(r"\s+", " ", text).strip().upper()

                    if sender_phone and norm_text in STOP_KEYWORDS:
                        matching = db.execute(
                            "SELECT id, proctor_id, roll_no FROM students WHERE parent_phone = ?",
                            (sender_phone,),
                        ).fetchall()
                        if matching:
                            db.execute(
                                "UPDATE students SET opted_out = 1, updated_at = datetime('now') WHERE parent_phone = ?",
                                (sender_phone,),
                            )
                            by_proctor = defaultdict(list)
                            for s in matching:
                                by_proctor[s["proctor_id"]].append(s["roll_no"])
                            for p_id, rolls in by_proctor.items():
                                db.execute(
                                    "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
                                    (
                                        p_id,
                                        "PARENT_OPT_OUT_VIA_WHATSAPP",
                                        json.dumps({"keyword": norm_text, "rollNos": rolls, "phoneMasked": mask_phone(sender_phone)}),
                                    ),
                                )
                            opt_outs_processed += len(matching)
                        continue

                    interactive_id = _extract_interactive_id(msg)
                    poll_match = POLL_REPLY_ID_REGEX.match(interactive_id)
                    if poll_match:
                        rec_out = record_interactive_poll_reply(
                            db=db,
                            poll_recipient_id=int(poll_match.group(1)),
                            option_index=int(poll_match.group(2)),
                            sender_phone=sender_phone,
                            source="whatsapp_webhook",
                        )
                        if rec_out["ok"]:
                            poll_replies_processed += 1
                        continue

                    if sender_phone and text:
                        ctx_wamid = str((msg.get("context") or {}).get("id") or "").strip()
                        target = None
                        if ctx_wamid:
                            target = db.execute(
                                "SELECT id, proctor_id, poll_id, student_id, roll_no, parent_phone FROM poll_recipients WHERE whatsapp_message_id = ?",
                                (ctx_wamid,),
                            ).fetchone()
                        if not target:
                            target = db.execute(
                                """
                                SELECT pr.id, pr.proctor_id, pr.poll_id, pr.student_id, pr.roll_no, pr.parent_phone
                                FROM poll_recipients pr
                                JOIN polls p ON p.id = pr.poll_id
                                WHERE pr.parent_phone = ? AND p.status IN ('sent', 'closed')
                                ORDER BY CASE WHEN p.status = 'sent' THEN 0 ELSE 1 END, pr.id DESC
                                LIMIT 1
                                """,
                                (sender_phone,),
                            ).fetchone()
                        if target:
                            record_unmatched_poll_reply(
                                db=db,
                                proctor_id=target["proctor_id"],
                                poll_id=target["poll_id"],
                                student_id=target["student_id"],
                                roll_no=target["roll_no"],
                                parent_phone=target["parent_phone"],
                                reply_text=text,
                                whatsapp_message_id=msg_id,
                            )
                            unmatched_processed += 1

    return {
        "ok": True,
        "statusesProcessed": statuses_processed,
        "optOutsProcessed": opt_outs_processed,
        "pollRepliesProcessed": poll_replies_processed,
        "unmatchedRepliesProcessed": unmatched_processed,
    }


@router.post("/sms")
async def receive_sms_webhook(request: Request):
    """Receive forwarded incoming parent SMS replies (STOP opt-outs and poll votes)."""
    _webhook_limiter.check(request.client.host if request.client else "local")
    db = request.app.state.db
    config = request.app.state.config

    expected_tok = str(config.android_sms_gateway_token or "").strip()
    if expected_tok:
        candidates = {
            (request.headers.get("authorization") or "").strip(),
            (request.headers.get("x-sms-token") or "").strip(),
            (request.query_params.get("token") or "").strip(),
        }
        if expected_tok not in candidates:
            raise HTTPException(status_code=401, detail="Invalid SMS webhook token.")

    ctype = (request.headers.get("content-type") or "").lower()
    if "application/json" in ctype:
        try:
            payload = await request.json()
        except Exception:
            payload = {}
    else:
        form = await request.form()
        payload = dict(form)

    nested = payload.get("payload") if isinstance(payload.get("payload"), dict) else (
        payload.get("data") if isinstance(payload.get("data"), dict) else {}
    )
    raw_from = (
        payload.get("from")
        or payload.get("sender")
        or payload.get("phone")
        or payload.get("phoneNumber")
        or nested.get("phoneNumber")
        or nested.get("from")
        or nested.get("sender")
        or ""
    )
    raw_text = (
        payload.get("message")
        or payload.get("text")
        or payload.get("body")
        or nested.get("message")
        or nested.get("text")
        or ""
    )
    raw_digits = re.sub(r"[^\d]", "", str(raw_from or ""))
    if len(raw_digits) == 11 and raw_digits.startswith("0") and raw_digits[1] in "6789":
        raw_digits = f"91{raw_digits[1:]}"
    elif len(raw_digits) == 10 and raw_digits[0] in "6789":
        raw_digits = f"91{raw_digits}"
    sender_phone = f"+{raw_digits}" if raw_digits else ""
    last10 = raw_digits[-10:] if len(raw_digits) >= 10 else ""
    text = str(raw_text or "").strip()
    if not sender_phone or not text:
        raise HTTPException(status_code=400, detail="Both sender phone ('from') and 'message' are required.")

    norm_text = re.sub(r"\s+", " ", text).strip().upper()
    if norm_text in STOP_KEYWORDS:
        with db:
            matching = db.execute(
                "SELECT id, proctor_id, roll_no FROM students WHERE parent_phone = ?",
                (sender_phone,),
            ).fetchall()
            if matching:
                db.execute(
                    "UPDATE students SET opted_out = 1, updated_at = datetime('now') WHERE parent_phone = ?",
                    (sender_phone,),
                )
                by_proctor = defaultdict(list)
                for s in matching:
                    by_proctor[s["proctor_id"]].append(s["roll_no"])
                for p_id, rolls in by_proctor.items():
                    db.execute(
                        "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
                        (
                            p_id,
                            "PARENT_OPT_OUT_VIA_SMS",
                            json.dumps({"keyword": norm_text, "rollNos": rolls, "phoneMasked": mask_phone(sender_phone)}),
                        ),
                    )
        return {"ok": True, "type": "opt_out", "updated": len(matching)}

    target = db.execute(
        """
        SELECT pr.id, pr.proctor_id, pr.poll_id, pr.student_id, pr.roll_no, pr.parent_phone, p.options_json
        FROM poll_recipients pr
        JOIN polls p ON p.id = pr.poll_id
        WHERE (pr.parent_phone = ? OR (? != '' AND pr.parent_phone LIKE ?))
          AND p.status IN ('sent', 'closed')
        ORDER BY CASE WHEN p.status = 'sent' THEN 0 ELSE 1 END, pr.id DESC
        LIMIT 1
        """,
        (sender_phone, last10, f"%{last10}"),
    ).fetchone()
    if not target:
        matching_students = db.execute(
            "SELECT id, proctor_id, roll_no FROM students WHERE parent_phone = ? OR (? != '' AND parent_phone LIKE ?)",
            (sender_phone, last10, f"%{last10}"),
        ).fetchall()
        if not matching_students:
            return {"ok": True, "type": "ignored", "reason": "No matching student or active poll recipient."}
        triage = triage_parent_sms_reply(text)
        tag = triage["tag"]
        with db:
            for st_row in matching_students:
                db.execute(
                    """
                    INSERT INTO counselling_notes (proctor_id, student_id, roll_no, note_text, follow_up_date)
                    VALUES (?, ?, ?, ?, '')
                    """,
                    (
                        st_row["proctor_id"],
                        st_row["id"],
                        st_row["roll_no"],
                        f"[Parent SMS | {tag}] {text}"[:1000],
                    ),
                )
        return {"ok": True, "type": "parent_sms", "tag": tag, "urgent": triage["urgent"], "saved": len(matching_students)}

    try:
        options = json.loads(target.get("options_json") or "[]")
    except Exception:
        options = []

    matched_idx = None
    if text.isdigit():
        num = int(text)
        if 1 <= num <= len(options):
            matched_idx = num - 1
    if matched_idx is None:
        lower_txt = text.lower()
        for idx, opt in enumerate(options):
            if str(opt).strip().lower() == lower_txt:
                matched_idx = idx
                break

    with db:
        if matched_idx is not None:
            res = record_interactive_poll_reply(
                db=db,
                poll_recipient_id=target["id"],
                option_index=matched_idx,
                sender_phone=sender_phone,
                source="sms_webhook",
            )
            return {"ok": True, "type": "poll_reply", **res}
        record_unmatched_poll_reply(
            db=db,
            proctor_id=target["proctor_id"],
            poll_id=target["poll_id"],
            student_id=target["student_id"],
            roll_no=target["roll_no"],
            parent_phone=target["parent_phone"],
            reply_text=text,
        )
    return {"ok": True, "type": "free_text", "rollNo": target["roll_no"]}
