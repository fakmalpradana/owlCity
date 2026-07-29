from datetime import UTC, datetime

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.db import get_connection
from app.health_contracts import HealthComponent, HealthProbeRegistry, HealthResponse

router = APIRouter(prefix="/api/v1", tags=["health"])


def database_health(request: Request) -> HealthComponent:
    connections = get_connection(request)
    try:
        next(connections).execute(text("SELECT 1"))
    except (RuntimeError, SQLAlchemyError):
        return HealthComponent(
            service="database",
            status="unavailable",
            detail="Database tidak tersedia",
            checked_at=datetime.now(UTC),
        )
    finally:
        connections.close()
    return HealthComponent(
        service="database",
        status="ok",
        detail="Database tersedia",
        checked_at=datetime.now(UTC),
    )


def worker_health() -> HealthComponent:
    return HealthComponent(
        service="worker",
        status="degraded",
        detail="Worker heartbeat belum tersedia",
        checked_at=datetime.now(UTC),
    )


def probes(request: Request) -> HealthProbeRegistry:
    return request.app.state.health_probes


@router.get("/health", response_model=HealthResponse)
async def health(request: Request) -> HealthResponse:
    database = await run_in_threadpool(database_health, request)
    services = [database, worker_health(), await probes(request).llm()]
    status = "ok" if database.status == "ok" else "degraded"
    return HealthResponse(status=status, services=services)


@router.get("/health/database", response_model=HealthComponent)
def database(request: Request) -> HealthComponent:
    return database_health(request)


@router.get("/health/worker", response_model=HealthComponent)
def worker() -> HealthComponent:
    return worker_health()


@router.get("/health/llm", response_model=HealthComponent)
async def llm(request: Request) -> HealthComponent:
    return await probes(request).llm()
