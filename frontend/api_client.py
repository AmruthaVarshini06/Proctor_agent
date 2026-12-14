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
        try:
            with httpx.Client(timeout=120.0) as client:
                resp = client.request(method, url, headers=self._headers(), json=json_body)
        except httpx.TimeoutException:
            raise ApiError("Request timed out while waiting for the server. Please try again.", 504)
        except httpx.RequestError:
            raise ApiError("Could not reach the backend server. Please wait a moment and try again.", 503)
        try:
            data = resp.json()
        except Exception:
            data = {}
        if resp.status_code >= 400:
            raise ApiError(data.get("error") or f"Request failed ({resp.status_code})", resp.status_code, data)
        return data

    def upload(self, path: str, files_payload: list[tuple], form_data: dict | None = None) -> dict:
        url = f"{self.base_url}{path}"
        try:
            with httpx.Client(timeout=120.0) as client:
                resp = client.post(url, headers=self._headers(), files=files_payload, data=form_data or {})
        except httpx.TimeoutException:
            raise ApiError("File processing timed out. Try a smaller file or split large PDFs/folders.", 504)
        except httpx.RequestError:
            raise ApiError("Could not reach the backend server during upload. Please try again.", 503)
        try:
            data = resp.json()
        except Exception:
            data = {}
        if resp.status_code >= 400:
            raise ApiError(data.get("error") or f"Upload failed ({resp.status_code})", resp.status_code, data)
        return data

    def download_text(self, path: str) -> str:
        url = f"{self.base_url}{path}"
        try:
            with httpx.Client(timeout=45.0) as client:
                resp = client.get(url, headers=self._headers())
        except httpx.TimeoutException:
            raise ApiError("Download timed out. Please try again.", 504)
        except httpx.RequestError:
            raise ApiError("Could not reach the backend server for download.", 503)
        if resp.status_code >= 400:
            try:
                data = resp.json()
                msg = data.get("error") or f"Download failed ({resp.status_code})"
            except Exception:
                msg = f"Download failed ({resp.status_code})"
            raise ApiError(msg, resp.status_code)
        return resp.text
