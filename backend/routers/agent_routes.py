import json
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from ..auth import SlidingWindowRateLimiter, get_current_proctor
from ..lib.agent_runner import run_proctor_agent, translate_draft_with_gemini
from ..lib.agent_tools import get_owned_students_for_proctor
from ..lib.draft_validator import (
    WHITELISTED_PLACEHOLDERS,
    ensure_identity_prefix,
    validate_draft_template,
    validate_poll_draft,
    verify_translation_placeholders,
)

router = APIRouter(prefix="/api", tags=["agent-drafts"])
_gemini_limiter = SlidingWindowRateLimiter(
    max_requests=30,
    window_seconds=15 * 60,
    message="Too many AI requests. Please wait a few minutes and try again.",
)

ALLOWED_FILTERS = {"all", "fee_due", "low_attendance", "course_pending", "custom_rolls"}


def _format_poll_row(row: dict) -> dict:
    try:
        opts = json.loads(row.get("options_json") or "[]")
    except Exception:
        opts = []
    return {**row, "options": opts}


class AgentTaskBody(BaseModel):
    task: str = ""


class MessageDraftCreateBody(BaseModel):
    title: str = ""
    templateText: str = ""
    recipientFilter: str = "all"


class MessageDraftUpdateBody(BaseModel):
    title: str | None = None
    templateText: str | None = None
    recipientFilter: str | None = None
    translatedText: str | None = None
    translatedLanguage: str | None = None


class TranslateBody(BaseModel):
    targetLanguage: str = ""


class PollDraftBody(BaseModel):
    question: str | None = None
    options: list[str] | None = None
    recipientFilter: str | None = None


@router.post("/agent/task")
def agent_task(body: AgentTaskBody, request: Request, proctor: dict = Depends(get_current_proctor)):
    _gemini_limiter.check(request.client.host if request.client else "local")
    db = request.app.state.db
    config = request.app.state.config
    agent_opts = getattr(request.app.state, "agent_options", {})

    task = body.task.strip()
    if not task:
        raise HTTPException(status_code=400, detail="Please describe the task for the proctor agent.")

    res = run_proctor_agent(
        db=db,
        proctor=proctor,
        task=task,
        model=config.gemini_model,
        api_key=config.gemini_api_key,
        **agent_opts,
    )

    with db:
        db.execute(
            "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
            (
                proctor["id"],
                "AGENT_TASK_RUN",
                json.dumps(
                    {
                        "status": res["status"],
                        "toolCalls": [t["name"] for t in (res.get("toolCalls") or [])],
                        "createdDrafts": len(res.get("createdDrafts") or []),
                        "createdPolls": len(res.get("createdPolls") or []),
                    }
                ),
            ),
        )

    if not res["ok"] and res["status"] != "completed":
        code = 503 if res["status"] == "unconfigured" else 502
        raise HTTPException(status_code=code, detail=res.get("error") or "Agent failed.")

    return res


@router.get("/drafts")
def list_drafts(request: Request, proctor: dict = Depends(get_current_proctor)):
    db = request.app.state.db
    messages = db.execute(
        """
        SELECT id, title, template_text, status, recipient_filter, target_rolls_json,
               translated_language, translated_text, content_hash, created_at, updated_at
        FROM message_drafts WHERE proctor_id = ? ORDER BY id DESC
        """,
        (proctor["id"],),
    ).fetchall()
    polls = [
        _format_poll_row(r)
        for r in db.execute(
            "SELECT id, question, options_json, status, recipient_filter, created_at, closed_at FROM polls WHERE proctor_id = ? ORDER BY id DESC",
            (proctor["id"],),
        ).fetchall()
    ]
    return {"whitelistedPlaceholders": WHITELISTED_PLACEHOLDERS, "messages": messages, "polls": polls}


@router.post("/drafts/messages", status_code=201)
def create_message_draft(body: MessageDraftCreateBody, request: Request, proctor: dict = Depends(get_current_proctor)):
    db = request.app.state.db
    title = body.title.strip()[:120]
    raw_template = body.templateText.strip()
    flt = body.recipientFilter if body.recipientFilter in ALLOWED_FILTERS else "all"

    if len(title) < 2:
        raise HTTPException(status_code=400, detail="Draft title must be at least 2 characters.")

    students = get_owned_students_for_proctor(db, proctor["id"])["students"]
    check = validate_draft_template(raw_template, students)
    if not check["valid"]:
        raise HTTPException(status_code=400, detail=check["reason"])

    final_template = ensure_identity_prefix(raw_template, proctor)
    with db:
        cur = db.execute(
            "INSERT INTO message_drafts (proctor_id, title, template_text, status, recipient_filter) VALUES (?, ?, ?, 'draft', ?)",
            (proctor["id"], title, final_template, flt),
        )
        draft_id = cur.lastrowid
        db.execute(
            "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
            (proctor["id"], "MESSAGE_DRAFT_CREATED", json.dumps({"draftId": draft_id, "source": "manual", "recipientFilter": flt})),
        )

    draft = db.execute("SELECT * FROM message_drafts WHERE id = ? AND proctor_id = ?", (draft_id, proctor["id"])).fetchone()
    return {"draft": draft}


@router.put("/drafts/messages/{draft_id}")
def update_message_draft(draft_id: int, body: MessageDraftUpdateBody, request: Request, proctor: dict = Depends(get_current_proctor)):
    db = request.app.state.db
    existing = db.execute("SELECT * FROM message_drafts WHERE id = ? AND proctor_id = ?", (draft_id, proctor["id"])).fetchone()
    if not existing:
        raise HTTPException(status_code=404, detail="Message draft not found.")
    if existing["status"] in ("sent", "cancelled"):
        raise HTTPException(status_code=400, detail=f"Cannot edit a {existing['status']} draft.")

    title = body.title.strip()[:120] if isinstance(body.title, str) else existing["title"]
    raw_template = body.templateText.strip() if isinstance(body.templateText, str) else existing["template_text"]
    flt = body.recipientFilter if body.recipientFilter in ALLOWED_FILTERS else existing["recipient_filter"]

    students = get_owned_students_for_proctor(db, proctor["id"])["students"]
    check = validate_draft_template(raw_template, students)
    if not check["valid"]:
        raise HTTPException(status_code=400, detail=check["reason"])

    final_template = ensure_identity_prefix(raw_template, proctor)
    trans_lang = existing["translated_language"] or ""
    trans_text = existing["translated_text"] or ""

    if isinstance(body.translatedText, str):
        next_trans = body.translatedText.strip()
        if not next_trans:
            trans_lang = ""
            trans_text = ""
        else:
            t_check = verify_translation_placeholders(final_template, next_trans)
            if not t_check["valid"]:
                raise HTTPException(status_code=400, detail=t_check["reason"])
            pii_check = validate_draft_template(next_trans, students)
            if not pii_check["valid"]:
                raise HTTPException(status_code=400, detail=pii_check["reason"])
            trans_text = next_trans
            trans_lang = body.translatedLanguage or trans_lang or "Custom"
    elif final_template != existing["template_text"]:
        trans_lang = ""
        trans_text = ""

    with db:
        db.execute(
            """
            UPDATE message_drafts
            SET title = ?, template_text = ?, recipient_filter = ?,
                translated_language = ?, translated_text = ?,
                status = 'draft', content_hash = '', updated_at = datetime('now')
            WHERE id = ? AND proctor_id = ?
            """,
            (title, final_template, flt, trans_lang, trans_text, draft_id, proctor["id"]),
        )
        db.execute(
            "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
            (proctor["id"], "MESSAGE_DRAFT_UPDATED", json.dumps({"draftId": draft_id, "recipientFilter": flt})),
        )

    updated = db.execute("SELECT * FROM message_drafts WHERE id = ? AND proctor_id = ?", (draft_id, proctor["id"])).fetchone()
    return {"draft": updated}


@router.post("/drafts/messages/{draft_id}/translate")
def translate_message_draft(draft_id: int, body: TranslateBody, request: Request, proctor: dict = Depends(get_current_proctor)):
    _gemini_limiter.check(request.client.host if request.client else "local")
    db = request.app.state.db
    config = request.app.state.config
    translate_opts = getattr(request.app.state, "translate_options", {})

    existing = db.execute("SELECT * FROM message_drafts WHERE id = ? AND proctor_id = ?", (draft_id, proctor["id"])).fetchone()
    if not existing:
        raise HTTPException(status_code=404, detail="Message draft not found.")

    students = get_owned_students_for_proctor(db, proctor["id"])["students"]
    res = translate_draft_with_gemini(
        template_text=existing["template_text"],
        target_language=body.targetLanguage,
        owned_students=students,
        model=config.gemini_model,
        api_key=config.gemini_api_key,
        **translate_opts,
    )
    if not res["ok"]:
        raise HTTPException(status_code=400, detail=res["error"])

    with db:
        db.execute(
            """
            UPDATE message_drafts
            SET translated_language = ?, translated_text = ?, status = 'draft', content_hash = '', updated_at = datetime('now')
            WHERE id = ? AND proctor_id = ?
            """,
            (res["targetLanguage"], res["translatedText"], draft_id, proctor["id"]),
        )
        db.execute(
            "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
            (proctor["id"], "MESSAGE_DRAFT_TRANSLATED", json.dumps({"draftId": draft_id, "targetLanguage": res["targetLanguage"]})),
        )

    updated = db.execute("SELECT * FROM message_drafts WHERE id = ? AND proctor_id = ?", (draft_id, proctor["id"])).fetchone()
    return {"draft": updated}


@router.delete("/drafts/messages/{draft_id}")
def delete_message_draft(draft_id: int, request: Request, proctor: dict = Depends(get_current_proctor)):
    db = request.app.state.db
    existing = db.execute("SELECT id FROM message_drafts WHERE id = ? AND proctor_id = ?", (draft_id, proctor["id"])).fetchone()
    if not existing:
        raise HTTPException(status_code=404, detail="Message draft not found.")
    with db:
        db.execute("DELETE FROM message_drafts WHERE id = ? AND proctor_id = ?", (draft_id, proctor["id"]))
    return {"ok": True}


@router.post("/drafts/polls", status_code=201)
def create_poll_draft(body: PollDraftBody, request: Request, proctor: dict = Depends(get_current_proctor)):
    db = request.app.state.db
    check = validate_poll_draft(body.question, body.options)
    if not check["valid"]:
        raise HTTPException(status_code=400, detail=check["reason"])

    flt = body.recipientFilter if (body.recipientFilter in ALLOWED_FILTERS and body.recipientFilter != "custom_rolls") else "all"
    with db:
        cur = db.execute(
            "INSERT INTO polls (proctor_id, question, options_json, status, recipient_filter) VALUES (?, ?, ?, 'draft', ?)",
            (proctor["id"], check["question"], json.dumps(check["options"]), flt),
        )
        poll_id = cur.lastrowid
        db.execute(
            "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
            (proctor["id"], "POLL_DRAFT_CREATED", json.dumps({"pollId": poll_id, "source": "manual", "optionCount": len(check["options"])})),
        )
    poll = db.execute("SELECT * FROM polls WHERE id = ? AND proctor_id = ?", (poll_id, proctor["id"])).fetchone()
    return {"poll": _format_poll_row(poll)}


@router.put("/drafts/polls/{poll_id}")
def update_poll_draft(poll_id: int, body: PollDraftBody, request: Request, proctor: dict = Depends(get_current_proctor)):
    db = request.app.state.db
    existing = db.execute("SELECT * FROM polls WHERE id = ? AND proctor_id = ?", (poll_id, proctor["id"])).fetchone()
    if not existing:
        raise HTTPException(status_code=404, detail="Poll draft not found.")
    if existing["status"] != "draft":
        raise HTTPException(status_code=400, detail=f"Cannot edit a {existing['status']} poll.")

    opts = body.options if body.options is not None else json.loads(existing["options_json"] or "[]")
    check = validate_poll_draft(body.question if body.question is not None else existing["question"], opts)
    if not check["valid"]:
        raise HTTPException(status_code=400, detail=check["reason"])

    flt = (
        body.recipientFilter
        if (body.recipientFilter in ALLOWED_FILTERS and body.recipientFilter != "custom_rolls")
        else existing["recipient_filter"]
    )
    with db:
        db.execute(
            "UPDATE polls SET question = ?, options_json = ?, recipient_filter = ? WHERE id = ? AND proctor_id = ?",
            (check["question"], json.dumps(check["options"]), flt, poll_id, proctor["id"]),
        )
        db.execute(
            "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
            (proctor["id"], "POLL_DRAFT_UPDATED", json.dumps({"pollId": poll_id, "optionCount": len(check["options"])})),
        )
    updated = db.execute("SELECT * FROM polls WHERE id = ? AND proctor_id = ?", (poll_id, proctor["id"])).fetchone()
    return {"poll": _format_poll_row(updated)}


@router.delete("/drafts/polls/{poll_id}")
def delete_poll_draft(poll_id: int, request: Request, proctor: dict = Depends(get_current_proctor)):
    db = request.app.state.db
    existing = db.execute("SELECT id FROM polls WHERE id = ? AND proctor_id = ?", (poll_id, proctor["id"])).fetchone()
    if not existing:
        raise HTTPException(status_code=404, detail="Poll draft not found.")
    with db:
        db.execute("DELETE FROM polls WHERE id = ? AND proctor_id = ?", (poll_id, proctor["id"]))
    return {"ok": True}
