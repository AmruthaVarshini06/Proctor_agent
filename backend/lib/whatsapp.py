import base64
import hashlib
import hmac
import json
import re
import time
import httpx
from ..config import AppConfig


def format_whatsapp_recipient(phone: str | None) -> str:
    return re.sub(r"[^\d]", "", str(phone or ""))


def normalize_webhook_phone(wa_id_or_from: str | None) -> str:
    digits = re.sub(r"[^\d]", "", str(wa_id_or_from or ""))
    return f"+{digits}" if digits else ""


def verify_webhook_signature(*, raw_body: bytes, signature_header: str | None, app_secret: str) -> bool:
    if not app_secret or not raw_body or not isinstance(signature_header, str):
        return False
    trimmed = signature_header.strip()
    if not trimmed.startswith("sha256="):
        return False
    provided_hex = trimmed[len("sha256="):].lower()
    if not re.match(r"^[0-9a-f]{64}$", provided_hex):
        return False
    expected_hex = hmac.new(app_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(provided_hex, expected_hex)


def verify_webhook_token_match(provided_token: str | None, expected_token: str) -> bool:
    if not expected_token or not isinstance(provided_token, str):
        return False
    return hmac.compare_digest(provided_token.encode("utf-8"), expected_token.encode("utf-8"))


def classify_whatsapp_error(meta_error: dict | None) -> dict:
    meta_error = meta_error or {}
    code = int(meta_error.get("code") or 0)
    raw_msg = str((meta_error.get("error_data") or {}).get("details") or meta_error.get("message") or "WhatsApp delivery failed.")
    lower = raw_msg.lower()
    is_window = (
        code in (131047, 131026)
        or "24 hour" in lower
        or "24-hour" in lower
        or "re-engagement" in lower
        or "outside the allowed window" in lower
    )
    if is_window:
        return {
            "windowError": True,
            "errorCode": code or 131047,
            "errorMessage": (
                "24-hour WhatsApp messaging window expired for this parent. "
                "Ask the parent to send a message first, or use an approved Meta template."
            ),
        }
    return {"windowError": False, "errorCode": code, "errorMessage": raw_msg[:240]}


def is_whatsapp_configured(config: AppConfig | None) -> bool:
    if not config:
        return False
    if config.whatsapp_provider == "twilio":
        return bool(config.twilio_account_sid and config.twilio_auth_token and config.twilio_whatsapp_from)
    if config.whatsapp_provider == "android_sms":
        return bool(config.android_sms_gateway_url)
    return bool(config.whatsapp_token and config.whatsapp_phone_number_id)


def get_missing_whatsapp_credentials_error(config: AppConfig | None) -> str:
    if config and config.whatsapp_provider == "twilio":
        return "Live WhatsApp sending requires TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, and TWILIO_WHATSAPP_FROM in .env."
    if config and config.whatsapp_provider == "android_sms":
        return "Live SMS sending requires ANDROID_SMS_GATEWAY_URL in .env."
    return "Live WhatsApp sending requires WHATSAPP_TOKEN and WHATSAPP_PHONE_NUMBER_ID in .env."


def format_twilio_whatsapp_address(phone: str | None) -> str:
    trimmed = str(phone or "").strip()
    if not trimmed:
        return ""
    without_prefix = re.sub(r"^whatsapp:", "", trimmed, flags=re.IGNORECASE).strip()
    digits = re.sub(r"[^\d]", "", without_prefix)
    return f"whatsapp:+{digits}" if digits else ""


def format_text_poll_body(body_text: str, options: list[str]) -> str:
    safe_body = str(body_text or "").strip()
    safe_options = [f"{idx + 1}. {str(opt).strip()}" for idx, opt in enumerate((options or [])[:10])]
    return f"{safe_body}\n\nReply with an option number:\n" + "\n".join(safe_options)


def build_whatsapp_interactive_poll_payload(
    *, to: str, poll_recipient_id: int, body_text: str, options: list[str]
) -> dict:
    recipient_digits = format_whatsapp_recipient(to)
    safe_body = str(body_text or "").strip()[:1024]
    safe_options = list(options or [])[:10]

    if len(safe_options) <= 3:
        return {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": recipient_digits,
            "type": "interactive",
            "interactive": {
                "type": "button",
                "body": {"text": safe_body},
                "action": {
                    "buttons": [
                        {
                            "type": "reply",
                            "reply": {"id": f"poll:{poll_recipient_id}:{idx}", "title": str(opt)[:20]},
                        }
                        for idx, opt in enumerate(safe_options)
                    ]
                },
            },
        }

    return {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": recipient_digits,
        "type": "interactive",
        "interactive": {
            "type": "list",
            "body": {"text": safe_body},
            "action": {
                "button": "Choose option",
                "sections": [
                    {
                        "title": "Options",
                        "rows": [
                            {
                                "id": f"poll:{poll_recipient_id}:{idx}",
                                "title": str(opt)[:20],
                            }
                            for idx, opt in enumerate(safe_options)
                        ],
                    }
                ],
            },
        },
    }


def _send_meta_payload(
    *, token: str, phone_number_id: str, api_version: str, payload: dict, post_fn=None
) -> dict:
    url = f"https://graph.facebook.com/{api_version}/{phone_number_id}/messages"
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    try:
        if post_fn:
            resp = post_fn(url, headers=headers, json=payload, timeout=10.0)
        else:
            resp = httpx.post(url, headers=headers, json=payload, timeout=10.0)
        try:
            data = resp.json()
        except Exception:
            data = {}

        if 200 <= resp.status_code < 300 and (data.get("messages") or [{}])[0].get("id"):
            return {"ok": True, "messageId": str(data["messages"][0]["id"])}
        return {"ok": False, **classify_whatsapp_error(data.get("error"))}
    except httpx.TimeoutException:
        return {"ok": False, "windowError": False, "errorCode": 0, "errorMessage": "WhatsApp API request timed out."}
    except Exception:
        return {"ok": False, "windowError": False, "errorCode": 0, "errorMessage": "Network error while contacting WhatsApp Cloud API."}


def send_twilio_whatsapp_message(
    *, account_sid: str, auth_token: str, sender: str, to: str, body: str, post_fn=None
) -> dict:
    from_addr = format_twilio_whatsapp_address(sender)
    to_addr = format_twilio_whatsapp_address(to)
    if not from_addr or not to_addr:
        return {"ok": False, "windowError": False, "errorCode": 0, "errorMessage": "Invalid sender or recipient WhatsApp phone number."}

    url = f"https://api.twilio.com/2010-04-01/Accounts/{account_sid}/Messages.json"
    auth_header = base64.b64encode(f"{account_sid}:{auth_token}".encode("utf-8")).decode("ascii")
    headers = {"Authorization": f"Basic {auth_header}"}
    form = {"From": from_addr, "To": to_addr, "Body": str(body or "")}

    try:
        resp = post_fn(url, headers=headers, data=form, timeout=10.0) if post_fn else httpx.post(url, headers=headers, data=form, timeout=10.0)
        try:
            data = resp.json()
        except Exception:
            data = {}
        if 200 <= resp.status_code < 300 and data.get("sid"):
            return {"ok": True, "messageId": str(data["sid"])}
        code = int(data.get("code") or 0)
        msg = str(data.get("message") or "Twilio WhatsApp delivery failed.")
        is_window = code == 63016 or "freeform" in msg.lower()
        return {
            "ok": False,
            "windowError": is_window,
            "errorCode": code,
            "errorMessage": (
                'Twilio 24-hour sandbox window expired for this recipient. Ask them to re-send "join <code-word>" to your Twilio Sandbox number.'
                if is_window
                else msg[:240]
            ),
        }
    except httpx.TimeoutException:
        return {"ok": False, "windowError": False, "errorCode": 0, "errorMessage": "Twilio API request timed out."}
    except Exception:
        return {"ok": False, "windowError": False, "errorCode": 0, "errorMessage": "Network error while contacting Twilio API."}


def send_android_sms_gateway_message(
    *, gateway_url: str, token: str, to: str, body: str, post_fn=None
) -> dict:
    clean_url = str(gateway_url or "").strip()
    digits = format_whatsapp_recipient(to)
    if not clean_url or not digits:
        return {"ok": False, "windowError": False, "errorCode": 0, "errorMessage": "Invalid Android SMS Gateway URL or recipient phone."}

    is_sms_gate = (
        "sms-gate.app" in clean_url.lower()
        or "/3rdparty/" in clean_url.lower()
        or clean_url.rstrip("/").lower().endswith("/message")
        or clean_url.rstrip("/").lower().endswith("/messages")
    )

    headers = {"Content-Type": "application/json; charset=utf-8"}
    clean_tok = str(token or "").strip()
    if clean_tok:
        if is_sms_gate and not clean_tok.lower().startswith(("basic ", "bearer ")) and ":" in clean_tok:
            b64_creds = base64.b64encode(clean_tok.encode("utf-8")).decode("ascii")
            headers["Authorization"] = f"Basic {b64_creds}"
        else:
            headers["Authorization"] = clean_tok

    if is_sms_gate:
        payload = {"phoneNumbers": [f"+{digits}"], "textMessage": {"text": str(body or "")}}
    else:
        payload = {"to": f"+{digits}", "message": str(body or "")}

    try:
        if post_fn:
            resp = post_fn(clean_url, headers=headers, json=payload, timeout=10.0)
        else:
            # Escape non-ASCII as \uXXXX so gateways/relays that assume Latin-1 still decode Unicode cleanly.
            encoded_body = json.dumps(payload, ensure_ascii=True).encode("ascii")
            resp = httpx.post(clean_url, headers=headers, content=encoded_body, timeout=10.0)
        if 200 <= resp.status_code < 300:
            if not post_fn:
                # Pace live SMS requests slightly to avoid Android/carrier burst limits.
                time.sleep(0.8)
            return {"ok": True, "messageId": f"sms_{int(time.time() * 1000)}_{digits[-4:]}"}
        return {
            "ok": False,
            "windowError": False,
            "errorCode": resp.status_code,
            "errorMessage": (resp.text or f"Android SMS Gateway returned HTTP {resp.status_code}.")[:240],
        }
    except httpx.TimeoutException:
        return {"ok": False, "windowError": False, "errorCode": 0, "errorMessage": "Android SMS Gateway request timed out."}
    except Exception:
        return {
            "ok": False,
            "windowError": False,
            "errorCode": 0,
            "errorMessage": "Could not reach Android SMS Gateway. Ensure your phone and PC are on the same Wi-Fi and the app is running.",
        }


def send_configured_text(*, config: AppConfig, to: str, body: str, post_fn=None) -> dict:
    if config.whatsapp_provider == "twilio":
        return send_twilio_whatsapp_message(
            account_sid=config.twilio_account_sid,
            auth_token=config.twilio_auth_token,
            sender=config.twilio_whatsapp_from,
            to=to,
            body=body,
            post_fn=post_fn,
        )
    if config.whatsapp_provider == "android_sms":
        return send_android_sms_gateway_message(
            gateway_url=config.android_sms_gateway_url,
            token=config.android_sms_gateway_token,
            to=to,
            body=body,
            post_fn=post_fn,
        )
    digits = format_whatsapp_recipient(to)
    if not digits:
        return {"ok": False, "windowError": False, "errorCode": 0, "errorMessage": "Invalid recipient phone number."}
    return _send_meta_payload(
        token=config.whatsapp_token,
        phone_number_id=config.whatsapp_phone_number_id,
        api_version=config.whatsapp_api_version,
        payload={
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": digits,
            "type": "text",
            "text": {"preview_url": False, "body": str(body or "")},
        },
        post_fn=post_fn,
    )


def send_configured_poll(
    *, config: AppConfig, to: str, poll_recipient_id: int, body_text: str, options: list[str], post_fn=None
) -> dict:
    if config.whatsapp_provider == "twilio":
        return send_twilio_whatsapp_message(
            account_sid=config.twilio_account_sid,
            auth_token=config.twilio_auth_token,
            sender=config.twilio_whatsapp_from,
            to=to,
            body=format_text_poll_body(body_text, options),
            post_fn=post_fn,
        )
    if config.whatsapp_provider == "android_sms":
        return send_android_sms_gateway_message(
            gateway_url=config.android_sms_gateway_url,
            token=config.android_sms_gateway_token,
            to=to,
            body=format_text_poll_body(body_text, options),
            post_fn=post_fn,
        )
    payload = build_whatsapp_interactive_poll_payload(
        to=to, poll_recipient_id=poll_recipient_id, body_text=body_text, options=options
    )
    if not payload["to"]:
        return {"ok": False, "windowError": False, "errorCode": 0, "errorMessage": "Invalid recipient phone number."}
    return _send_meta_payload(
        token=config.whatsapp_token,
        phone_number_id=config.whatsapp_phone_number_id,
        api_version=config.whatsapp_api_version,
        payload=payload,
        post_fn=post_fn,
    )
