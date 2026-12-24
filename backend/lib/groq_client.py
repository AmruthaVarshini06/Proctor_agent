import os
import httpx

GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_GROQ_MODEL = "llama-3.1-8b-instant"


def groq_chat(
    *,
    system_instruction: str,
    user_prompt: str,
    api_key: str | None = None,
    model: str | None = None,
    json_mode: bool = False,
    timeout: float = 15.0,
) -> str | None:
    """Call Groq's OpenAI-compatible chat completions endpoint. Returns None if unconfigured or failed."""
    key = (api_key if api_key is not None else os.getenv("GROQ_API_KEY", "")).strip()
    if not key:
        return None
    chosen_model = (model or os.getenv("GROQ_MODEL") or DEFAULT_GROQ_MODEL).strip()
    payload: dict = {
        "model": chosen_model,
        "messages": [
            {"role": "system", "content": system_instruction},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.2,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    try:
        resp = httpx.post(
            GROQ_CHAT_URL,
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json=payload,
            timeout=timeout,
        )
        if resp.status_code != 200:
            return None
        data = resp.json()
        choices = data.get("choices") or []
        if not choices:
            return None
        content = (choices[0].get("message") or {}).get("content") or ""
        return content.strip() or None
    except Exception:
        return None
