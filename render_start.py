import asyncio
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
import httpx
import uvicorn
import websockets
from fastapi import Request, Response, WebSocket, WebSocketDisconnect
from backend.main import create_app

ROOT_DIR = Path(__file__).resolve().parent
APP_PATH = ROOT_DIR / "frontend" / "app.py"
STREAMLIT_PORT = int(os.getenv("STREAMLIT_INTERNAL_PORT", "8501"))
PUBLIC_PORT = int(os.getenv("PORT", "8000"))

HOP_BY_HOP = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "content-encoding",
    "content-length",
}


def _start_streamlit() -> subprocess.Popen:
    env = os.environ.copy()
    env["API_BASE_URL"] = f"http://127.0.0.1:{PUBLIC_PORT}"
    env["STREAMLIT_BROWSER_GATHER_USAGE_STATS"] = "false"
    cmd = [
        sys.executable,
        "-m",
        "streamlit",
        "run",
        str(APP_PATH),
        "--server.port",
        str(STREAMLIT_PORT),
        "--server.address",
        "127.0.0.1",
        "--server.headless",
        "true",
        "--server.enableCORS",
        "false",
        "--server.enableXsrfProtection",
        "false",
        "--browser.gatherUsageStats",
        "false",
    ]
    return subprocess.Popen(cmd, env=env, cwd=str(ROOT_DIR), stdin=subprocess.DEVNULL)


def _wait_for_port(host: str, port: int, timeout: float = 20.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.5):
                return True
        except OSError:
            time.sleep(0.3)
    return False


def build_combined_app():
    app = create_app()

    @app.websocket("/{full_path:path}")
    async def proxy_ws(websocket: WebSocket, full_path: str):
        await websocket.accept()
        qs = websocket.url.query
        target_url = f"ws://127.0.0.1:{STREAMLIT_PORT}/{full_path}"
        if qs:
            target_url = f"{target_url}?{qs}"

        subprotocols = websocket.headers.get("sec-websocket-protocol")
        extra_headers = {}
        if subprotocols:
            extra_headers["Sec-WebSocket-Protocol"] = subprotocols

        try:
            async with websockets.connect(target_url, additional_headers=extra_headers or None) as upstream:
                async def _client_to_upstream():
                    try:
                        while True:
                            msg = await websocket.receive()
                            if msg.get("type") == "websocket.disconnect":
                                break
                            if msg.get("bytes") is not None:
                                await upstream.send(msg["bytes"])
                            elif msg.get("text") is not None:
                                await upstream.send(msg["text"])
                    except WebSocketDisconnect:
                        pass

                async def _upstream_to_client():
                    try:
                        async for data in upstream:
                            if isinstance(data, bytes):
                                await websocket.send_bytes(data)
                            else:
                                await websocket.send_text(data)
                    except Exception:
                        pass

                await asyncio.wait(
                    [
                        asyncio.create_task(_client_to_upstream()),
                        asyncio.create_task(_upstream_to_client()),
                    ],
                    return_when=asyncio.FIRST_COMPLETED,
                )
        except Exception:
            pass
        finally:
            try:
                await websocket.close()
            except Exception:
                pass

    @app.api_route("/{full_path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"])
    async def proxy_http(request: Request, full_path: str):
        qs = request.url.query
        target_url = f"http://127.0.0.1:{STREAMLIT_PORT}/{full_path}"
        if qs:
            target_url = f"{target_url}?{qs}"

        fwd_headers = {
            k: v for k, v in request.headers.items() if k.lower() not in HOP_BY_HOP and k.lower() != "host"
        }
        body = await request.body()
        try:
            async with httpx.AsyncClient(timeout=60.0, follow_redirects=False) as client:
                resp = await client.request(
                    method=request.method,
                    url=target_url,
                    headers=fwd_headers,
                    content=body,
                )
            resp_headers = {k: v for k, v in resp.headers.items() if k.lower() not in HOP_BY_HOP}
            return Response(content=resp.content, status_code=resp.status_code, headers=resp_headers)
        except Exception as exc:
            return Response(
                content=f"Portal starting up, please refresh in a few seconds. ({exc})",
                status_code=503,
                media_type="text/plain",
            )

    return app


if __name__ == "__main__":
    st_proc = _start_streamlit()
    _wait_for_port("127.0.0.1", STREAMLIT_PORT, timeout=20.0)
    try:
        uvicorn.run(build_combined_app(), host="0.0.0.0", port=PUBLIC_PORT)
    finally:
        st_proc.terminate()
