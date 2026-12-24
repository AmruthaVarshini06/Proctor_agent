import os
import secrets
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

EPHEMERAL_JWT_SECRET = secrets.token_hex(32)


@dataclass
class AppConfig:
    port: int
    dry_run: bool
    db_path: str
    database_url: str
    jwt_secret: str
    gemini_api_key: str
    gemini_model: str
    groq_api_key: str
    groq_model: str
    whatsapp_provider: str
    whatsapp_token: str
    whatsapp_phone_number_id: str
    whatsapp_verify_token: str
    whatsapp_app_secret: str
    whatsapp_api_version: str
    twilio_account_sid: str
    twilio_auth_token: str
    twilio_whatsapp_from: str
    android_sms_gateway_url: str
    android_sms_gateway_token: str


def load_config(overrides: dict | None = None) -> AppConfig:
    ov = overrides or {}
    port = int(ov.get("port") or os.getenv("PORT") or 8000)
    dry_run_raw = ov.get("dry_run") if "dry_run" in ov else os.getenv("DRY_RUN")
    dry_run = True if dry_run_raw is None else str(dry_run_raw).strip().lower() != "false"
    db_path = str(
        ov.get("db_path")
        or os.getenv("DB_PATH")
        or (Path.cwd() / "data" / "proctor.db")
    )
    database_url = str(ov.get("database_url") or os.getenv("DATABASE_URL") or "").strip()
    jwt_secret = str(ov.get("jwt_secret") or os.getenv("JWT_SECRET") or EPHEMERAL_JWT_SECRET)
    whatsapp_token = str(ov.get("whatsapp_token") or os.getenv("WHATSAPP_TOKEN") or "")
    whatsapp_phone_number_id = str(
        ov.get("whatsapp_phone_number_id") or os.getenv("WHATSAPP_PHONE_NUMBER_ID") or ""
    )
    twilio_account_sid = str(
        ov.get("twilio_account_sid") or os.getenv("TWILIO_ACCOUNT_SID") or ""
    )
    twilio_auth_token = str(
        ov.get("twilio_auth_token") or os.getenv("TWILIO_AUTH_TOKEN") or ""
    )
    twilio_whatsapp_from = str(
        ov.get("twilio_whatsapp_from") or os.getenv("TWILIO_WHATSAPP_FROM") or ""
    )
    android_sms_gateway_url = str(
        ov.get("android_sms_gateway_url") or os.getenv("ANDROID_SMS_GATEWAY_URL") or ""
    )
    android_sms_gateway_token = str(
        ov.get("android_sms_gateway_token") or os.getenv("ANDROID_SMS_GATEWAY_TOKEN") or ""
    )

    provider_raw = ov.get("whatsapp_provider") or os.getenv("WHATSAPP_PROVIDER")
    if not provider_raw:
        provider_raw = "twilio" if (twilio_account_sid and not whatsapp_token) else "meta"

    return AppConfig(
        port=port,
        dry_run=dry_run,
        db_path=db_path,
        database_url=database_url,
        jwt_secret=jwt_secret,
        gemini_api_key=str(ov.get("gemini_api_key") or os.getenv("GEMINI_API_KEY") or ""),
        gemini_model=str(ov.get("gemini_model") or os.getenv("GEMINI_MODEL") or "gemini-3.5-flash-lite"),
        groq_api_key=str(ov.get("groq_api_key") or os.getenv("GROQ_API_KEY") or ""),
        groq_model=str(ov.get("groq_model") or os.getenv("GROQ_MODEL") or "llama-3.1-8b-instant"),
        whatsapp_provider=str(provider_raw).strip().lower(),
        whatsapp_token=whatsapp_token,
        whatsapp_phone_number_id=whatsapp_phone_number_id,
        whatsapp_verify_token=str(
            ov.get("whatsapp_verify_token") or os.getenv("WHATSAPP_VERIFY_TOKEN") or ""
        ),
        whatsapp_app_secret=str(
            ov.get("whatsapp_app_secret") or os.getenv("WHATSAPP_APP_SECRET") or ""
        ),
        whatsapp_api_version=str(
            ov.get("whatsapp_api_version") or os.getenv("WHATSAPP_API_VERSION") or "v21.0"
        ),
        twilio_account_sid=twilio_account_sid,
        twilio_auth_token=twilio_auth_token,
        twilio_whatsapp_from=twilio_whatsapp_from,
        android_sms_gateway_url=android_sms_gateway_url,
        android_sms_gateway_token=android_sms_gateway_token,
    )
