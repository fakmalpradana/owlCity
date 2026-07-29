from uuid import uuid4

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import RequestResponseEndpoint

from app.db import configure_application_engine
from app.health_contracts import HealthProbeRegistry, default_health_probes
from app.routes.health import router as health_router
from app.settings import Settings


def create_app(
    settings: Settings | None = None,
    probes: HealthProbeRegistry | None = None,
) -> FastAPI:
    settings = settings or Settings()
    app = FastAPI()
    configure_application_engine(settings)
    app.state.health_probes = probes or default_health_probes
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.allowed_origins),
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


app = create_app()
