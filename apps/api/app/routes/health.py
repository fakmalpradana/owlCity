import asyncio
from collections.abc import Callable
from datetime import UTC, datetime

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from worker.healthcheck import check_heartbeat

from app.db import get_connection
from app.health_contracts import (
    HealthComponent,
    HealthProbeCoordinator,
    HealthProbeRegistry,
    HealthResponse,
)

router = APIRouter(prefix="/api/v1", tags=["health"])
PROBE_TIMEOUT_S = 1.0
OVERALL_TIMEOUT_S = 2.5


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


def coordinator(request: Request) -> HealthProbeCoordinator:
    return request.app.state.health_probe_coordinator


def unavailable(service: str) -> HealthComponent:
    details = {
        "database": "Database tidak tersedia",
        "redis": "Redis tidak tersedia",
        "worker": "Worker heartbeat tidak tersedia",
        "llm": "Probe LLM tidak tersedia",
    }
    return HealthComponent(
        service=service,
        status="degraded" if service == "llm" else "unavailable",
        detail=details[service],
        checked_at=datetime.now(UTC),
    )


async def bounded_sync_probe(
    probe: Callable[[Request], HealthComponent],
    request: Request,
    service: str,
) -> HealthComponent:
    return await coordinator(request).run(
        service,
        lambda: run_in_threadpool(probe, request),
        timeout_s=PROBE_TIMEOUT_S,
        fallback=lambda: unavailable(service),
    )


async def bounded_llm_probe(request: Request) -> HealthComponent:
    registry = probes(request)
    return await coordinator(request).run(
        "llm",
        registry.probe,
        timeout_s=min(PROBE_TIMEOUT_S, registry.timeout_s),
        fallback=lambda: unavailable("llm"),
    )


@router.get("/health", response_model=HealthResponse)
async def health(request: Request) -> HealthResponse:
    try:
        services = list(
            await asyncio.wait_for(
                asyncio.gather(
                    bounded_sync_probe(database_health, request, "database"),
                    bounded_sync_probe(redis_health, request, "redis"),
                    bounded_sync_probe(worker_health, request, "worker"),
                    bounded_llm_probe(request),
                ),
                timeout=OVERALL_TIMEOUT_S,
            )
        )
    except TimeoutError:
        services = [
            unavailable("database"),
            unavailable("redis"),
            unavailable("worker"),
            unavailable("llm"),
        ]
    database, redis, _, _ = services
    status = (
        "ok"
        if database.status == "ok" and redis.status == "ok"
        else "degraded"
    )
    return HealthResponse(status=status, services=services)


@router.get("/health/database", response_model=HealthComponent)
async def database(request: Request) -> HealthComponent:
    return await bounded_sync_probe(database_health, request, "database")


@router.get("/health/worker", response_model=HealthComponent)
async def worker(request: Request) -> HealthComponent:
    return await bounded_sync_probe(worker_health, request, "worker")


@router.get("/health/llm", response_model=HealthComponent)
async def llm(request: Request) -> HealthComponent:
    return await bounded_llm_probe(request)
