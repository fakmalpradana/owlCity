from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from redis import Redis
from sqlalchemy.engine import Engine
from starlette.middleware.base import RequestResponseEndpoint

from app.db import (
    create_engine_from_settings,
    create_health_engine_from_settings,
    create_reader_engine_from_settings,
)
from app.health_contracts import (
    HealthComponent,
    HealthProbeCoordinator,
    HealthProbeRegistry,
    default_health_probes,
)
from app.llm import CopilotConfig, ollama_status
from app.logging_setup import configure as configure_logging
from app.logging_setup import log_request
from app.routes.api_v1 import router as api_v1_router
from app.routes.health import router as health_router
from app.settings import Settings

EngineFactory = Callable[[Settings], Engine]

# Cesium is versioned by its directory contents and never edited in place, so it
# can be cached hard. Everything else in /ui is the application itself.
IMMUTABLE_PREFIX = "/vendor/"


class RevalidatingStaticFiles(StaticFiles):
    """Make the browser re-check app files, and cache vendored libraries hard.

    Without this, a returning visitor keeps running the previous index.html and
    viewer.js out of cache after a deploy. That is not theoretical: shipping the
    Cesium viewer served a stale three.js module to an already-open browser and
    the map came up blank. ETags make the recheck a 304, so the cost is one
    conditional request per small file.
    """

    def file_response(self, full_path, stat_result, scope, status_code=200):  # type: ignore[override]
        response = super().file_response(full_path, stat_result, scope, status_code)
        path = scope.get("path", "")
        response.headers["Cache-Control"] = (
            "public, max-age=31536000, immutable"
            if IMMUTABLE_PREFIX in path
            else "no-cache"
        )
        return response


def make_llm_probe(settings: Settings) -> Callable[[], Awaitable[HealthComponent]]:
    """Report the configured default provider without contacting Gemini."""

    async def probe() -> HealthComponent:
        if settings.llm_default_provider == "gemini":
            ready = bool(settings.gemini_enabled and settings.gemini_api_key
                         and settings.gemini_model)
            return HealthComponent(
                service="llm",
                status="ok" if ready else "degraded",
                detail=(f"Gemini siap dengan model {settings.gemini_model}" if ready
                        else "Gemini belum dikonfigurasi di .env"),
                checked_at=datetime.now(UTC),
                metadata={"provider": "gemini"},
            )
        async with httpx.AsyncClient() as client:
            status = await ollama_status(settings.ollama_base_url, settings.ollama_model, client)
        return HealthComponent(
            service="llm",
            status="ok" if status.available else "degraded",
            detail=status.detail,
            checked_at=datetime.now(UTC),
            metadata={"provider": "ollama", "model": status.model},
        )

    return probe


def create_app(
    settings: Settings | None = None,
    probes: HealthProbeRegistry | None = None,
    *,
    engine_factory: EngineFactory = create_engine_from_settings,
    reader_engine_factory: EngineFactory = create_reader_engine_from_settings,
    health_engine_factory: EngineFactory = create_health_engine_from_settings,
) -> FastAPI:
    runtime_settings = settings or Settings()
    health_probes = probes or default_health_probes

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        application_engine = engine_factory(runtime_settings)
        try:
            reader_engine = reader_engine_factory(runtime_settings)
        except BaseException:
            application_engine.dispose()
            raise
        try:
            health_engine = health_engine_factory(runtime_settings)
        except BaseException:
            reader_engine.dispose()
            application_engine.dispose()
            raise
        app.state.db_engine = application_engine
        app.state.reader_db_engine = reader_engine
        app.state.health_db_engine = health_engine
        try:
            yield
        finally:
            try:
                await app.state.health_probe_coordinator.close()
            finally:
                try:
                    app.state.redis_client.close()
                finally:
                    try:
                        app.state.health_db_engine.dispose()
                    finally:
                        try:
                            app.state.reader_db_engine.dispose()
                        finally:
                            app.state.db_engine.dispose()

    configure_logging(runtime_settings.log_level)
    app = FastAPI(lifespan=lifespan)
    app.state.health_probes = health_probes
    app.state.health_probe_coordinator = HealthProbeCoordinator()
    app.state.redis_client = Redis.from_url(
        runtime_settings.redis_url,
        socket_connect_timeout=0.5,
        socket_timeout=0.5,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(runtime_settings.allowed_origins),
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["*"],
        expose_headers=["X-Correlation-ID"],
    )

    @app.middleware("http")
    async def correlation_id(request: Request, call_next: RequestResponseEndpoint) -> Response:
        try:
            correlation_id = str(UUID(request.headers["X-Correlation-ID"]))
        except (KeyError, TypeError, ValueError):
            correlation_id = str(uuid4())
        request.state.correlation_id = correlation_id
        response = await call_next(request)
        response.headers["X-Correlation-ID"] = correlation_id
        return response

    # Added after correlation_id, so it wraps it: the id is already on
    # request.state by the time the log line is written in the finally block.
    app.middleware("http")(log_request)

    app.state.session_secret = runtime_settings.session_secret
    app.state.copilot_config = CopilotConfig.from_settings(runtime_settings)
    if probes is None:
        health_probes.register_llm_probe(make_llm_probe(runtime_settings))
    app.include_router(health_router)
    app.include_router(api_v1_router)
    # Mounted under /ui, not "/", so later route registration is never shadowed.
    static_root = Path(__file__).parent / "static"
    if static_root.is_dir():
        app.mount("/ui", RevalidatingStaticFiles(directory=static_root, html=True), name="ui")
    return app
