"""FastAPI application entrypoint.

Run:  uv run uvicorn reconciler_app.api.main:app --reload
"""

from __future__ import annotations

import hmac
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import Engine, text

from reconciler_app.api.routes import ingest, margins, pipeline, pricing, products, reconcile
from reconciler_app.core.config import Settings, get_settings
from reconciler_app.db.connection import make_engine, make_session_factory, run_migrations

PUBLIC_PATHS = frozenset({"/health", "/docs", "/openapi.json", "/redoc"})


def create_app(settings: Settings | None = None, engine: Engine | None = None) -> FastAPI:
    settings = settings or get_settings()
    engine = engine or make_engine(settings.database_url)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if settings.auto_migrate:
            run_migrations(settings.database_url)
        yield
        engine.dispose()

    app = FastAPI(
        title="Multi-Channel Fee & Margin Reconciler",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = make_session_factory(engine)

    if settings.api_key:
        expected_key = settings.api_key

        @app.middleware("http")
        async def _api_key_guard(request: Request, call_next):
            if request.url.path not in PUBLIC_PATHS:
                provided = request.headers.get("X-API-Key", "")
                if not hmac.compare_digest(provided, expected_key):
                    return JSONResponse({"detail": "Invalid or missing API key"}, status_code=401)
            return await call_next(request)

    @app.get("/health", tags=["ops"])
    def health():
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return {"status": "ok", "database": engine.dialect.name}

    for module in (ingest, products, reconcile, margins, pricing, pipeline):
        app.include_router(module.router)
    return app


app = create_app()
