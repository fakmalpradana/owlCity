from datetime import UTC, datetime

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from worker.healthcheck import check_heartbeat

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


def redis_health(request: Request) -> HealthComponent:
    try:
        available = request.app.state.redis_client.ping()
    except Exception:
        available = False
    if available is not True:
        return HealthComponent(
            service="redis",
            status="unavailable",
            detail="Redis tidak tersedia",
            checked_at=datetime.now(UTC),
        )
    return HealthComponent(
        service="redis",
        status="ok",
        detail="Redis tersedia",
        checked_at=datetime.now(UTC),
    )


def worker_health(request: Request) -> HealthComponent:
    result = check_heartbeat(
        request.app.state.redis_client,
        now=datetime.now(UTC),
    )
    if result.status != "ok":
        return HealthComponent(
            service="worker",
            status="unavailable",
            detail="Worker heartbeat tidak tersedia",
            checked_at=datetime.now(UTC),
        )
    return HealthComponent(
        service="worker",
        status="ok",
        detail="Worker tersedia",
        checked_at=datetime.now(UTC),
        metadata={"concurrency": 1},
    )


def probes(request: Request) -> HealthProbeRegistry:
    return request.app.state.health_probes


@router.get("/health", response_model=HealthResponse)
async def health(request: Request) -> HealthResponse:
    database = await run_in_threadpool(database_health, request)
    redis = await run_in_threadpool(redis_health, request)
    worker = await run_in_threadpool(worker_health, request)
    services = [database, redis, worker, await probes(request).llm()]
    status = (
        "ok"
        if database.status == "ok" and redis.status == "ok"
        else "degraded"
    )
    return HealthResponse(status=status, services=services)


@router.get("/health/database", response_model=HealthComponent)
def database(request: Request) -> HealthComponent:
    return database_health(request)


@router.get("/health/worker", response_model=HealthComponent)
def worker(request: Request) -> HealthComponent:
    return worker_health(request)


@router.get("/health/llm", response_model=HealthComponent)
async def llm(request: Request) -> HealthComponent:
    return await probes(request).llm()
