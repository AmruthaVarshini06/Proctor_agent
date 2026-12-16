from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from .config import AppConfig, load_config
from .db import init_database, seed_demo_data
from .lib.whatsapp import is_whatsapp_configured
from .routers import (
    agent_routes,
    auth_routes,
    import_routes,
    messages_routes,
    polls_routes,
    proctor_routes,
    webhook_routes,
)


def create_app(
    *,
    db=None,
    config: AppConfig | None = None,
    gemini_options: dict | None = None,
    agent_options: dict | None = None,
    translate_options: dict | None = None,
    whatsapp_options: dict | None = None,
) -> FastAPI:
    cfg = config or load_config()
    conn = db or init_database(cfg.db_path, cfg.database_url)
    seed_demo_data(conn)

    app = FastAPI(title="Proctor Agent API", version="2.0.0")
    app.state.config = cfg
    app.state.db = conn
    app.state.gemini_options = gemini_options or {}
    app.state.agent_options = agent_options or {}
    app.state.translate_options = translate_options or {}
    app.state.whatsapp_options = whatsapp_options or {}

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(HTTPException)
    async def http_exception_handler(_request: Request, exc: HTTPException):
        if isinstance(exc.detail, dict):
            return JSONResponse(status_code=exc.status_code, content=exc.detail)
        return JSONResponse(status_code=exc.status_code, content={"error": str(exc.detail)})

    @app.get("/api/health")
    def health():
        return {
            "ok": True,
            "dryRun": cfg.dry_run,
            "whatsappProvider": cfg.whatsapp_provider,
            "whatsappConfigured": is_whatsapp_configured(cfg),
        }

    app.include_router(auth_routes.router)
    app.include_router(proctor_routes.router)
    app.include_router(import_routes.router)
    app.include_router(agent_routes.router)
    app.include_router(messages_routes.router)
    app.include_router(polls_routes.router)
    app.include_router(webhook_routes.router)

    return app


app = create_app()
