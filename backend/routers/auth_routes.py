import json
import re
import bcrypt
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from ..auth import SlidingWindowRateLimiter, get_current_proctor, sign_proctor_token

router = APIRouter(prefix="/api/auth", tags=["auth"])
_auth_limiter = SlidingWindowRateLimiter(
    max_requests=60,
    window_seconds=15 * 60,
    message="Too many authentication attempts. Please wait a few minutes and try again.",
)


ALLOWED_EMAIL_DOMAIN = "@adityauniversity.in"


def _is_aditya_email(email: str) -> bool:
    return email.endswith(ALLOWED_EMAIL_DOMAIN) and len(email) > len(ALLOWED_EMAIL_DOMAIN)


class RegisterBody(BaseModel):
    name: str = ""
    email: str = ""
    password: str = ""
    department: str = ""


class LoginBody(BaseModel):
    email: str = ""
    password: str = ""


def _get_counts(db, proctor_id: int) -> dict:
    return {
        "rangesCount": db.execute("SELECT COUNT(*) AS c FROM roll_ranges WHERE proctor_id = ?", (proctor_id,)).fetchone()["c"],
        "studentsCount": db.execute("SELECT COUNT(*) AS c FROM students WHERE proctor_id = ?", (proctor_id,)).fetchone()["c"],
        "unsentDraftsCount": db.execute(
            "SELECT COUNT(*) AS c FROM message_drafts WHERE proctor_id = ? AND status IN ('draft', 'approved')",
            (proctor_id,),
        ).fetchone()["c"],
        "unsentPollsCount": db.execute(
            "SELECT COUNT(*) AS c FROM polls WHERE proctor_id = ? AND status = 'draft'",
            (proctor_id,),
        ).fetchone()["c"],
    }


@router.post("/register", status_code=201)
def register(body: RegisterBody, request: Request):
    _auth_limiter.check(request.client.host if request.client else "local")
    db = request.app.state.db
    config = request.app.state.config

    name = body.name.strip()[:80]
    email = body.email.strip()[:120].lower()
    password = body.password
    department = body.department.strip()[:80]

    if len(name) < 2:
        raise HTTPException(status_code=400, detail="Full name must be at least 2 characters.")
    if not re.match(r"^[^\s@]+@[^\s@]+\.[^\s@]+$", email):
        raise HTTPException(status_code=400, detail="Please enter a valid email address.")
    if not _is_aditya_email(email):
        raise HTTPException(status_code=400, detail="Only @adityauniversity.in email addresses are allowed.")
    if len(password) < 8 or len(password) > 128:
        raise HTTPException(status_code=400, detail="Password must be between 8 and 128 characters.")

    existing = db.execute("SELECT id FROM proctors WHERE email = ?", (email,)).fetchone()
    if existing:
        raise HTTPException(status_code=409, detail="An account with this email already exists.")

    pw_hash = bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=10)).decode("utf-8")
    with db:
        cur = db.execute(
            "INSERT INTO proctors (name, email, password_hash, department) VALUES (?, ?, ?, ?)",
            (name, email, pw_hash, department),
        )
        proctor_id = cur.lastrowid
        db.execute(
            "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
            (proctor_id, "PROCTOR_REGISTERED", json.dumps({"department": department or None})),
        )

    proctor = db.execute(
        "SELECT id, name, email, department, created_at FROM proctors WHERE id = ?",
        (proctor_id,),
    ).fetchone()
    token = sign_proctor_token(proctor, config.jwt_secret)
    return {
        "token": token,
        "proctor": proctor,
        "dryRun": config.dry_run,
        "counts": _get_counts(db, proctor["id"]),
    }


@router.post("/login")
def login(body: LoginBody, request: Request):
    _auth_limiter.check(request.client.host if request.client else "local")
    db = request.app.state.db
    config = request.app.state.config

    email = body.email.strip()[:120].lower()
    password = body.password
    if not email or not password:
        raise HTTPException(status_code=400, detail="Email and password are required.")
    if not _is_aditya_email(email):
        raise HTTPException(status_code=403, detail="Only @adityauniversity.in email addresses are allowed to sign in.")

    user = db.execute("SELECT * FROM proctors WHERE email = ?", (email,)).fetchone()
    if not user or not bcrypt.checkpw(password.encode("utf-8"), user["password_hash"].encode("utf-8")):
        raise HTTPException(status_code=401, detail="Invalid email or password.")

    with db:
        db.execute(
            "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
            (user["id"], "PROCTOR_LOGIN", json.dumps({"method": "password"})),
        )

    proctor = {
        "id": user["id"],
        "name": user["name"],
        "email": user["email"],
        "department": user["department"],
        "created_at": user["created_at"],
    }
    token = sign_proctor_token(proctor, config.jwt_secret)
    return {
        "token": token,
        "proctor": proctor,
        "dryRun": config.dry_run,
        "counts": _get_counts(db, proctor["id"]),
    }


@router.get("/me")
def me(request: Request, proctor: dict = Depends(get_current_proctor)):
    db = request.app.state.db
    config = request.app.state.config
    return {
        "proctor": proctor,
        "dryRun": config.dry_run,
        "counts": _get_counts(db, proctor["id"]),
    }
