from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from redis import Redis
from sqlalchemy.engine import Engine
from starlette.middleware.base import RequestResponseEndpoint

from app.db import create_engine_from_settings, create_health_engine_from_settings
from app.health_contracts import (
    HealthProbeCoordinator,
    HealthProbeRegistry,
    default_health_probes,
)
from app.routes.health import router as health_router
from app.settings import Settings

EngineFactory = Callable[[Settings], Engine]


def create_app(
    settings: Settings | None = None,
    probes: HealthProbeRegistry | None = None,
    *,
    engine_factory: EngineFactory = create_engine_from_settings,
    health_engine_factory: EngineFactory = create_health_engine_from_settings,
) -> FastAPI:
    runtime_settings = settings or Settings()
    health_probes = probes or default_health_probes

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        application_engine = engine_factory(runtime_settings)
        try:
            health_engine = health_engine_factory(runtime_settings)
        except BaseException:
            application_engine.dispose()
            raise
        app.state.db_engine = application_engine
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
                        app.state.db_engine.dispose()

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
        allow_methods=["GET"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def correlation_id(
        request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        response = await call_next(request)
        response.headers["X-Correlation-ID"] = request.headers.get(
            "X-Correlation-ID", str(uuid4())
        )
        return response

    app.include_router(health_router)
    return app
