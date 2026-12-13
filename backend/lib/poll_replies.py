import json
import sqlite3
from datetime import datetime, timezone
from .phone import mask_phone


def record_interactive_poll_reply(
    *,
    db: sqlite3.Connection,
    poll_recipient_id: int,
    option_index: int,
    sender_phone: str | None = None,
    source: str = "whatsapp_webhook",
) -> dict:
    recipient = db.execute("SELECT * FROM poll_recipients WHERE id = ?", (poll_recipient_id,)).fetchone()
    if not recipient:
        return {"ok": False, "reason": "recipient_not_found"}

    if sender_phone and recipient["parent_phone"] != sender_phone:
        return {"ok": False, "reason": "sender_phone_mismatch"}

    poll = db.execute("SELECT * FROM polls WHERE id = ?", (recipient["poll_id"],)).fetchone()
    if not poll or poll["status"] == "cancelled":
        return {"ok": False, "reason": "poll_unavailable"}

    try:
        options = json.loads(poll["options_json"] or "[]")
    except Exception:
        options = []

    if not isinstance(option_index, int) or option_index < 0 or option_index >= len(options):
        return {"ok": False, "reason": "invalid_option_index"}

    option_text = str(options[option_index])
    is_late = poll["status"] == "closed"
    answered_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

    try:
        history = json.loads(recipient["answer_history_json"] or "[]")
        if not isinstance(history, list):
            history = []
    except Exception:
        history = []

    history.append(
        {
            "optionIndex": option_index,
            "optionText": option_text,
            "answeredAt": answered_at,
            "late": is_late,
            "source": source,
        }
    )

    db.execute(
        """
        UPDATE poll_recipients
        SET latest_answer_index = ?,
            latest_answer_text = ?,
            answered_at = ?,
            late_after_close = ?,
            answer_history_json = ?,
            updated_at = datetime('now')
        WHERE id = ? AND proctor_id = ?
        """,
        (
            option_index,
            option_text,
            answered_at,
            1 if is_late else 0,
            json.dumps(history),
            recipient["id"],
            recipient["proctor_id"],
        ),
    )

    db.execute(
        "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
        (
            recipient["proctor_id"],
            "POLL_REPLY_RECORDED",
            json.dumps(
                {
                    "pollId": poll["id"],
                    "rollNo": recipient["roll_no"],
                    "optionIndex": option_index,
                    "optionText": option_text,
                    "late": is_late,
                    "source": source,
                    "phoneMasked": mask_phone(recipient["parent_phone"]),
                }
            ),
        ),
    )

    return {
        "ok": True,
        "pollId": poll["id"],
        "rollNo": recipient["roll_no"],
        "optionText": option_text,
        "late": is_late,
        "historyLength": len(history),
    }


def record_unmatched_poll_reply(
    *,
    db: sqlite3.Connection,
    proctor_id: int,
    parent_phone: str,
    reply_text: str,
    poll_id: int | None = None,
    student_id: int | None = None,
    roll_no: str = "",
    whatsapp_message_id: str = "",
) -> dict:
    clean_text = str(reply_text or "").strip()[:500]
    if not clean_text:
        return {"ok": False}

    db.execute(
        """
        INSERT INTO poll_unmatched_replies (
          proctor_id, poll_id, student_id, roll_no, parent_phone, reply_text, whatsapp_message_id
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (proctor_id, poll_id, student_id, roll_no, parent_phone, clean_text, whatsapp_message_id),
    )
    db.execute(
        "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
        (
            proctor_id,
            "POLL_UNMATCHED_REPLY",
            json.dumps(
                {
                    "pollId": poll_id,
                    "rollNo": roll_no,
                    "phoneMasked": mask_phone(parent_phone),
                    "preview": clean_text[:80],
                }
            ),
        ),
    )
    return {"ok": True}
