import os
import httpx

DEFAULT_API_BASE = os.getenv("API_BASE_URL", "http://127.0.0.1:8000")


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400, payload: dict | None = None):
        super().__init__(message)
        self.status = status
        self.payload = payload or {}


class ProctorApiClient:
    def __init__(self, base_url: str = DEFAULT_API_BASE, token: str | None = None):
        self.base_url = base_url.rstrip("/")
        self.token = token

    def _headers(self) -> dict:
        headers = {}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def request(self, method: str, path: str, json_body: dict | None = None) -> dict:
        url = f"{self.base_url}{path}"
        with httpx.Client(timeout=30.0) as client:
            resp = client.request(method, url, headers=self._headers(), json=json_body)
        try:
            data = resp.json()
        except Exception:
            data = {}
        if resp.status_code >= 400:
            raise ApiError(data.get("error") or f"Request failed ({resp.status_code})", resp.status_code, data)
        return data

    def upload(self, path: str, files_payload: list[tuple], form_data: dict | None = None) -> dict:
        url = f"{self.base_url}{path}"
        with httpx.Client(timeout=60.0) as client:
            resp = client.post(url, headers=self._headers(), files=files_payload, data=form_data or {})
        try:
            data = resp.json()
        except Exception:
            data = {}
        if resp.status_code >= 400:
            raise ApiError(data.get("error") or f"Upload failed ({resp.status_code})", resp.status_code, data)
        return data

    def download_text(self, path: str) -> str:
        url = f"{self.base_url}{path}"
        with httpx.Client(timeout=30.0) as client:
            resp = client.get(url, headers=self._headers())
        if resp.status_code >= 400:
            try:
                data = resp.json()
                msg = data.get("error") or f"Download failed ({resp.status_code})"
            except Exception:
                msg = f"Download failed ({resp.status_code})"
            raise ApiError(msg, resp.status_code)
        return resp.text
