import asyncio
import json
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import app.correlation as app_correlation
import app.db as app_db
import pytest
from app.db import get_connection
from app.health_contracts import (
    HealthComponent,
    HealthProbeCoordinator,
    HealthProbeRegistry,
    default_llm_probe,
)
from app.main import create_app as create_foundation_app
from app.routes import health as health_routes
from app.settings import Settings
from fastapi import Depends, Request
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.pool import QueuePool


def create_app(*args: object, **kwargs: object):
    kwargs.setdefault("reader_engine_factory", kwargs["engine_factory"])
    return create_foundation_app(*args, **kwargs)


class FakeRedis:
    def __init__(self) -> None:
        self.available = True
        self.ping_response = True
        self.heartbeat: bytes | None = None
        self.heartbeat_ttl = -2

    def ping(self) -> bool:
        if not self.available:
            raise ConnectionError("redis-password=do-not-return")
        return self.ping_response

    def get(self, key: str) -> bytes | None:
        assert key == "owlcity:worker:heartbeat"
        if not self.available:
            raise ConnectionError("redis-password=do-not-return")
        return self.heartbeat

    def ttl(self, key: str) -> int:
        assert key == "owlcity:worker:heartbeat"
        if not self.available:
            raise ConnectionError("redis-password=do-not-return")
        return self.heartbeat_ttl

    def close(self) -> None:
        pass


def make_settings(tmp_path: Path, **overrides: object) -> Settings:
    values: dict[str, object] = {
        "storage_root": tmp_path,
        "database_url": "postgresql+psycopg://owlcity_api:api-secret@db:5432/citydb",
        "reader_database_url": ("postgresql+psycopg://owlcity_reader:reader-secret@db:5432/citydb"),
        "migration_database_url": "postgresql+psycopg://postgres:migration-secret@db:5432/citydb",
        "redis_url": "redis://redis:6379/0",
        "allowed_origins": ("http://localhost:3000",),
        "ollama_base_url": "http://host.docker.internal:11434",
        "ollama_model": "qwen2.5:3b",
        "worker_heartbeat_ttl_s": 30,
    }
    values.update(overrides)
    return Settings(**values)


def sqlite_engine(_: Settings) -> Engine:
    return create_engine("sqlite://", connect_args={"check_same_thread": False})


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    app = create_app(
        make_settings(tmp_path),
        HealthProbeRegistry(default_llm_probe),
        engine_factory=sqlite_engine,
        health_engine_factory=sqlite_engine,
    )
    app.state.redis_client = FakeRedis()
    with TestClient(app) as test_client:
        yield test_client


def test_settings_require_explicit_runtime_values(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "STORAGE_ROOT",
        "DATABASE_URL",
        "READER_DATABASE_URL",
        "REDIS_URL",
        "ALLOWED_ORIGINS",
        "OLLAMA_BASE_URL",
        "OLLAMA_MODEL",
        "WORKER_HEARTBEAT_TTL_S",
    ):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(ValidationError):
        Settings()


@pytest.mark.parametrize(
    "overrides",
    (
        {"database_url": "postgresql+psycopg://postgres:secret@db:5432/citydb"},
        {"database_url": "mysql://owlcity_api:secret@db:3306/citydb"},
        {"database_url": "postgresql+psycopg://owlcity_api:secret@db:5432/citydb?user=postgres"},
        {"database_url": "postgresql+psycopg://owlcity_api:secret@db:5432/citydb?host=other"},
        {"database_url": "postgresql+psycopg://owlcity_api:secret@db:5432/citydb?dbname=other"},
        {"database_url": "postgresql+psycopg://owlcity_api:secret@db:5432"},
        {"reader_database_url": ("postgresql+psycopg://owlcity_api:secret@db:5432/citydb")},
        {"reader_database_url": ("postgresql+psycopg://owlcity_reader:secret@other:5432/citydb")},
        {"reader_database_url": ("postgresql+psycopg://owlcity_reader:secret@db:5432/other")},
        {
            "reader_database_url": (
                "postgresql+psycopg://owlcity_reader:secret@db:5432/citydb"
                "?options=-c%20default_transaction_read_only=off"
            )
        },
        {"migration_database_url": "postgresql+psycopg://owlcity_api:secret@db:5432/citydb"},
        {"migration_database_url": "postgresql+psycopg://postgres:secret@db:5432/other"},
        {
            "migration_database_url": (
                "postgresql+psycopg://postgres:secret@db:5432/citydb?user=postgres"
            )
        },
        {
            "migration_database_url": (
                "postgresql+psycopg://postgres:secret@db:5432/citydb?host=other"
            )
        },
        {"redis_url": "https://redis.example"},
        {"ollama_base_url": "redis://ollama.example"},
        {"allowed_origins": ("*",)},
        # Unencrypted origin on a real host: the deployment case this protects.
        {"allowed_origins": ("http://owlcity.example",)},
        {"allowed_origins": ("https://example.com/app",)},
        {"allowed_origins": ("not-a-url",)},
        {"worker_heartbeat_ttl_s": 29},
        {"worker_heartbeat_ttl_s": 31},
    ),
)
def test_settings_reject_unsafe_values(tmp_path: Path, overrides: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        make_settings(tmp_path, **overrides)


def test_a_deployed_https_origin_is_accepted(tmp_path: Path) -> None:
    """The old validator was localhost-only, so the app could not start deployed."""
    settings = make_settings(
        tmp_path, allowed_origins=("https://owlcity.example", "http://127.0.0.1:8000")
    )
    assert settings.allowed_origins == (
        "https://owlcity.example",
        "http://127.0.0.1:8000",
    )


def test_migration_url_must_be_explicit_and_distinct(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, migration_database_url=None)

    with pytest.raises(ValueError, match="MIGRATION_DATABASE_URL"):
        settings.require_migration_database_url()


def test_app_state_excludes_settings_and_migration_url(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    app = create_app(
        settings,
        HealthProbeRegistry(default_llm_probe),
        engine_factory=sqlite_engine,
        health_engine_factory=sqlite_engine,
    )

    assert "settings" not in app.state._state
    assert settings.migration_database_url not in app.state._state.values()
    assert settings.database_url not in app.state._state.values()
    assert settings.reader_database_url not in app.state._state.values()


def test_health_routes_are_get_only(client: TestClient) -> None:
    for path in (
        "/api/v1/health",
        "/api/v1/health/database",
        "/api/v1/health/worker",
        "/api/v1/health/llm",
    ):
        assert client.get(path).status_code == 200
        assert client.post(path).status_code == 405


def test_aggregate_health_has_exact_services_and_worker_degradation(client: TestClient) -> None:
    response = client.get("/api/v1/health")

    assert response.json()["status"] == "ok"
    assert [service["service"] for service in response.json()["services"]] == [
        "database",
        "redis",
        "worker",
        "llm",
    ]
    assert response.json()["services"][2]["status"] == "unavailable"


def test_valid_worker_heartbeat_is_reported_without_exposing_worker_id(
    client: TestClient,
) -> None:
    redis = client.app.state.redis_client
    redis.heartbeat = json.dumps(
        {
            "workerId": "worker-secret-hostname",
            "concurrency": 1,
            "lastSeen": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        }
    ).encode()
    redis.heartbeat_ttl = 30

    response = client.get("/api/v1/health/worker")

    assert response.json()["status"] == "ok"
    assert response.json()["metadata"] == {"concurrency": 1}
    assert "worker-secret-hostname" not in response.text


def test_redis_failure_degrades_composite_health_without_exposing_error(
    client: TestClient,
) -> None:
    client.app.state.redis_client.available = False

    response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json()["status"] == "degraded"
    assert response.json()["services"][1]["status"] == "unavailable"
    assert "do-not-return" not in response.text


def test_non_pong_redis_response_degrades_composite_health(client: TestClient) -> None:
    client.app.state.redis_client.ping_response = False

    response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json()["status"] == "degraded"
    assert response.json()["services"][1]["status"] == "unavailable"


def test_llm_probe_exception_is_bounded_and_generic_for_both_routes(
    tmp_path: Path,
) -> None:
    async def secret_failure() -> HealthComponent:
        raise RuntimeError("ollama-token=do-not-return")

    app = create_app(
        make_settings(tmp_path),
        HealthProbeRegistry(secret_failure, timeout_s=0.02),
        engine_factory=sqlite_engine,
        health_engine_factory=sqlite_engine,
    )
    app.state.redis_client = FakeRedis()

    with TestClient(app) as client:
        individual = client.get("/api/v1/health/llm")
        composite = client.get("/api/v1/health")

    assert individual.status_code == composite.status_code == 200
    assert individual.json()["service"] == "llm"
    assert individual.json()["status"] == "degraded"
    assert composite.json()["services"][3]["status"] == "degraded"
    assert "do-not-return" not in individual.text + composite.text


def test_never_returning_llm_probe_times_out_for_both_routes(tmp_path: Path) -> None:
    async def never_returns() -> HealthComponent:
        await asyncio.Event().wait()
        raise AssertionError("unreachable")

    app = create_app(
        make_settings(tmp_path),
        HealthProbeRegistry(never_returns, timeout_s=0.02),
        engine_factory=sqlite_engine,
        health_engine_factory=sqlite_engine,
    )
    app.state.redis_client = FakeRedis()

    started = time.monotonic()
    with TestClient(app) as client:
        individual = client.get("/api/v1/health/llm")
        composite = client.get("/api/v1/health")
    elapsed = time.monotonic() - started

    assert elapsed < 0.5
    assert individual.status_code == composite.status_code == 200
    assert individual.json()["status"] == "degraded"
    assert composite.json()["services"][3]["status"] == "degraded"


def test_llm_deadline_survives_probe_that_consumes_first_cancellation() -> None:
    async def exercise() -> bool:
        async def ignores_timeout_cancellation() -> HealthComponent:
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                await asyncio.Event().wait()
            raise AssertionError("unreachable")

        probe = asyncio.create_task(
            HealthProbeRegistry(
                ignores_timeout_cancellation,
                timeout_s=0.02,
            ).llm()
        )
        await asyncio.sleep(0.08)
        completed_within_deadline = probe.done()
        if not completed_within_deadline:
            probe.cancel()
        try:
            await probe
        except asyncio.CancelledError:
            pass
        return completed_within_deadline

    assert asyncio.run(exercise()) is True


def test_uncooperative_llm_probe_is_single_flight_across_requests(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    invocations = 0
    release = threading.Event()

    async def uncooperative_probe() -> HealthComponent:
        nonlocal invocations
        invocations += 1
        while not release.is_set():
            try:
                await asyncio.sleep(0.005)
            except asyncio.CancelledError:
                continue
        return HealthComponent(
            service="llm",
            status="ok",
            detail="LLM tersedia",
            checked_at=datetime.now(UTC),
        )

    monkeypatch.setattr(health_routes, "PROBE_TIMEOUT_S", 0.02)
    app = create_app(
        make_settings(tmp_path),
        HealthProbeRegistry(uncooperative_probe, timeout_s=0.02),
        engine_factory=sqlite_engine,
        health_engine_factory=sqlite_engine,
    )
    app.state.redis_client = FakeRedis()

    with TestClient(app) as client:
        with ThreadPoolExecutor(max_workers=3) as executor:
            responses = list(
                executor.map(
                    lambda _: client.get("/api/v1/health/llm"),
                    range(3),
                )
            )
        assert [response.json()["status"] for response in responses] == [
            "degraded",
            "degraded",
            "degraded",
        ]
        assert client.get("/api/v1/health/llm").json()["status"] == "degraded"
        assert invocations == 1

        release.set()
        deadline = time.monotonic() + 0.2
        while app.state.health_probe_coordinator.has_in_flight and time.monotonic() < deadline:
            time.sleep(0.005)
        assert app.state.health_probe_coordinator.has_in_flight is False
        assert client.get("/api/v1/health/llm").json()["status"] == "ok"
        assert invocations == 2


def test_slow_sync_probe_is_single_flight_and_restarts_after_completion(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    invocations = 0
    release = threading.Event()

    def slow_database(request: object) -> HealthComponent:
        nonlocal invocations
        del request
        invocations += 1
        assert release.wait(0.5)
        return HealthComponent(
            service="database",
            status="ok",
            detail="Database tersedia",
            checked_at=datetime.now(UTC),
        )

    monkeypatch.setattr(health_routes, "PROBE_TIMEOUT_S", 0.02)
    monkeypatch.setattr(health_routes, "database_health", slow_database)
    app = create_app(
        make_settings(tmp_path),
        HealthProbeRegistry(default_llm_probe),
        engine_factory=sqlite_engine,
        health_engine_factory=sqlite_engine,
    )
    app.state.redis_client = FakeRedis()

    with TestClient(app) as client:
        with ThreadPoolExecutor(max_workers=4) as executor:
            responses = list(
                executor.map(
                    lambda _: client.get("/api/v1/health/database"),
                    range(4),
                )
            )
        assert [response.json()["status"] for response in responses] == [
            "unavailable",
            "unavailable",
            "unavailable",
            "unavailable",
        ]
        assert client.get("/api/v1/health/database").json()["status"] == "unavailable"
        assert invocations == 1

        release.set()
        deadline = time.monotonic() + 0.2
        while app.state.health_probe_coordinator.has_in_flight and time.monotonic() < deadline:
            time.sleep(0.005)
        assert app.state.health_probe_coordinator.has_in_flight is False
        assert client.get("/api/v1/health/database").json()["status"] == "ok"
        assert invocations == 2


def test_probe_coordinator_close_is_bounded_for_uncooperative_task() -> None:
    async def exercise() -> tuple[float, bool]:
        release = asyncio.Event()
        started = asyncio.Event()

        async def uncooperative() -> HealthComponent:
            started.set()
            try:
                await release.wait()
            except asyncio.CancelledError:
                await release.wait()
            return HealthComponent(
                service="llm",
                status="ok",
                detail="released",
                checked_at=datetime.now(UTC),
            )

        coordinator = HealthProbeCoordinator()
        waiter = asyncio.create_task(
            coordinator.run(
                "llm",
                uncooperative,
                timeout_s=0.01,
                fallback=lambda: HealthComponent(
                    service="llm",
                    status="degraded",
                    detail="timeout",
                    checked_at=datetime.now(UTC),
                ),
            )
        )
        await started.wait()
        assert (await waiter).status == "degraded"
        began = time.monotonic()
        await coordinator.close(timeout_s=0.01)
        elapsed = time.monotonic() - began
        release.set()
        await asyncio.sleep(0)
        return elapsed, coordinator.has_in_flight

    elapsed, has_in_flight = asyncio.run(exercise())

    assert elapsed < 0.1
    assert has_in_flight is False


def test_composite_probes_run_concurrently_and_keep_stable_order(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    started: set[str] = set()
    lock = threading.Lock()
    release = threading.Event()

    def concurrent_probe(service: str) -> HealthComponent:
        with lock:
            started.add(service)
            if len(started) == 3:
                release.set()
        assert release.wait(0.2)
        return HealthComponent(
            service=service,
            status="ok",
            detail=f"{service} test",
            checked_at=datetime.now(UTC),
        )

    monkeypatch.setattr(
        health_routes,
        "database_health",
        lambda request: concurrent_probe("database"),
    )
    monkeypatch.setattr(
        health_routes,
        "redis_health",
        lambda request: concurrent_probe("redis"),
    )
    monkeypatch.setattr(
        health_routes,
        "worker_health",
        lambda request: concurrent_probe("worker"),
    )
    app = create_app(
        make_settings(tmp_path),
        HealthProbeRegistry(default_llm_probe, timeout_s=0.1),
        engine_factory=sqlite_engine,
        health_engine_factory=sqlite_engine,
    )
    app.state.redis_client = FakeRedis()

    with TestClient(app) as client:
        response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert [component["service"] for component in response.json()["services"]] == [
        "database",
        "redis",
        "worker",
        "llm",
    ]
    assert response.json()["status"] == "ok"
    assert started == {"database", "redis", "worker"}


def test_composite_normalizes_slow_core_probes_before_caller_deadline(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    def slow_probe(service: str) -> HealthComponent:
        time.sleep(0.2)
        return HealthComponent(
            service=service,
            status="ok",
            detail="late secret result",
            checked_at=datetime.now(UTC),
        )

    monkeypatch.setattr(health_routes, "PROBE_TIMEOUT_S", 0.02)
    monkeypatch.setattr(health_routes, "database_health", lambda request: slow_probe("database"))
    monkeypatch.setattr(health_routes, "redis_health", lambda request: slow_probe("redis"))
    monkeypatch.setattr(health_routes, "worker_health", lambda request: slow_probe("worker"))
    app = create_app(
        make_settings(tmp_path),
        HealthProbeRegistry(default_llm_probe, timeout_s=0.02),
        engine_factory=sqlite_engine,
        health_engine_factory=sqlite_engine,
    )
    app.state.redis_client = FakeRedis()

    with TestClient(app) as client:
        started = time.monotonic()
        response = client.get("/api/v1/health")
        elapsed = time.monotonic() - started

    assert elapsed < 0.15
    assert response.status_code == 200
    assert response.json()["status"] == "degraded"
    assert [component["service"] for component in response.json()["services"]] == [
        "database",
        "redis",
        "worker",
        "llm",
    ]
    assert [component["status"] for component in response.json()["services"]] == [
        "unavailable",
        "unavailable",
        "unavailable",
        "degraded",
    ]
    assert "secret" not in response.text


def test_composite_overall_deadline_returns_stable_generic_fallbacks(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async def never_finishes(*args: object) -> HealthComponent:
        await asyncio.Event().wait()
        raise AssertionError("unreachable")

    monkeypatch.setattr(health_routes, "OVERALL_TIMEOUT_S", 0.02)
    monkeypatch.setattr(health_routes, "bounded_sync_probe", never_finishes)
    monkeypatch.setattr(
        health_routes,
        "bounded_llm_probe",
        lambda request: never_finishes(request),
    )
    app = create_app(
        make_settings(tmp_path),
        HealthProbeRegistry(default_llm_probe),
        engine_factory=sqlite_engine,
        health_engine_factory=sqlite_engine,
    )
    app.state.redis_client = FakeRedis()

    with TestClient(app) as client:
        response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json()["status"] == "degraded"
    assert [
        (component["service"], component["status"]) for component in response.json()["services"]
    ] == [
        ("database", "unavailable"),
        ("redis", "unavailable"),
        ("worker", "unavailable"),
        ("llm", "degraded"),
    ]


def test_llm_degradation_does_not_fail_api_health(client: TestClient) -> None:
    llm = client.get("/api/v1/health/llm").json()
    overall = client.get("/api/v1/health").json()
    assert llm["status"] == "degraded"
    assert overall["status"] == "ok"
    assert "ollama pull qwen2.5:3b" in llm["detail"]


def test_database_failure_is_generic_and_degrades_health(tmp_path: Path) -> None:
    engine = create_engine(
        f"sqlite:///{tmp_path / 'missing' / 'health.db'}",
        connect_args={"check_same_thread": False},
    )
    app = create_app(
        make_settings(tmp_path),
        HealthProbeRegistry(default_llm_probe),
        engine_factory=sqlite_engine,
        health_engine_factory=lambda _: engine,
    )
    app.state.redis_client = FakeRedis()

    with TestClient(app) as client:
        database = client.get("/api/v1/health/database")
        overall = client.get("/api/v1/health")

    assert database.status_code == 200
    assert database.json()["status"] == "unavailable"
    assert database.json()["detail"] == "Database tidak tersedia"
    assert str(tmp_path) not in database.text
    assert overall.json()["status"] == "degraded"


def test_health_uses_injected_llm_probe_and_correlation_id(tmp_path: Path) -> None:
    async def available_llm() -> HealthComponent:
        return HealthComponent(
            service="llm",
            status="ok",
            detail="LLM tersedia",
            checked_at=datetime.now(UTC),
        )

    app = create_app(
        make_settings(tmp_path),
        HealthProbeRegistry(available_llm),
        engine_factory=sqlite_engine,
        health_engine_factory=sqlite_engine,
    )
    supplied = "71AB255B-8D87-4C7B-B915-234AC58998C5"
    with TestClient(app) as injected_client:
        response = injected_client.get(
            "/api/v1/health/llm",
            headers={"Origin": "http://localhost:3000", "X-Correlation-ID": supplied},
        )

    assert response.json()["status"] == "ok"
    assert response.headers["X-Correlation-ID"] == str(UUID(supplied))
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert response.headers["access-control-expose-headers"] == "X-Correlation-ID"


@pytest.mark.parametrize("incoming", (None, "test-request", ""))
def test_missing_or_invalid_correlation_id_is_replaced_with_uuid(
    tmp_path: Path,
    incoming: str | None,
) -> None:
    app = create_app(
        make_settings(tmp_path),
        HealthProbeRegistry(default_llm_probe),
        engine_factory=sqlite_engine,
        health_engine_factory=sqlite_engine,
    )
    headers = {} if incoming is None else {"X-Correlation-ID": incoming}

    with TestClient(app) as client:
        response = client.get("/api/v1/health", headers=headers)

    assert str(UUID(response.headers["X-Correlation-ID"])) == response.headers["X-Correlation-ID"]
    assert response.headers["X-Correlation-ID"] != incoming


def test_error_handler_consumes_the_request_correlation_id_seam(
    tmp_path: Path,
) -> None:
    helper = getattr(app_correlation, "get_correlation_id", None)
    assert callable(helper)
    app = create_app(
        make_settings(tmp_path),
        HealthProbeRegistry(default_llm_probe),
        engine_factory=sqlite_engine,
        health_engine_factory=sqlite_engine,
    )

    @app.get("/_test/error")
    def fail(request: Request) -> None:
        raise ValueError(helper(request))

    @app.exception_handler(ValueError)
    async def value_error(request: Request, error: ValueError):
        from fastapi.responses import JSONResponse

        return JSONResponse(
            {"correlationId": helper(request), "detail": str(error)},
            status_code=500,
        )

    supplied = "71ab255b-8d87-4c7b-b915-234ac58998c5"
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/_test/error", headers={"X-Correlation-ID": supplied})

    assert response.status_code == 500
    assert response.json() == {
        "correlationId": supplied,
        "detail": supplied,
    }
    assert response.headers["X-Correlation-ID"] == supplied


@pytest.mark.parametrize("method", ("POST", "PATCH", "DELETE"))
def test_cors_preflight_permits_configured_write_methods(
    client: TestClient,
    method: str,
) -> None:
    response = client.options(
        "/api/v1/datasets/example",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": method,
            "Access-Control-Request-Headers": "content-type,x-correlation-id",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert method in response.headers["access-control-allow-methods"]


def test_cors_preflight_rejects_unconfigured_origin(client: TestClient) -> None:
    response = client.options(
        "/api/v1/datasets/example",
        headers={
            "Origin": "https://example.com",
            "Access-Control-Request-Method": "POST",
        },
    )

    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


def test_health_does_not_allow_unconfigured_cors_origin(client: TestClient) -> None:
    response = client.get("/api/v1/health", headers={"Origin": "https://example.com"})

    assert "access-control-allow-origin" not in response.headers


def test_llm_registry_normalizes_wrong_service_probe(tmp_path: Path) -> None:
    async def wrong_service() -> HealthComponent:
        return HealthComponent(
            service="database",
            status="ok",
            detail="wrong service",
            checked_at=datetime.now(UTC),
        )

    app = create_app(
        make_settings(tmp_path),
        HealthProbeRegistry(wrong_service),
        engine_factory=sqlite_engine,
        health_engine_factory=sqlite_engine,
    )
    with TestClient(app) as client:
        component = client.get("/api/v1/health/llm").json()

    assert component["service"] == "llm"
    assert component["status"] == "degraded"


def test_each_app_owns_its_engine(tmp_path: Path) -> None:
    first_engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    second_engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    first_health_engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    second_health_engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    first_reader_engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    second_reader_engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    first_app = create_app(
        make_settings(tmp_path / "first"),
        HealthProbeRegistry(default_llm_probe),
        engine_factory=lambda _: first_engine,
        reader_engine_factory=lambda _: first_reader_engine,
        health_engine_factory=lambda _: first_health_engine,
    )
    second_app = create_app(
        make_settings(tmp_path / "second"),
        HealthProbeRegistry(default_llm_probe),
        engine_factory=lambda _: second_engine,
        reader_engine_factory=lambda _: second_reader_engine,
        health_engine_factory=lambda _: second_health_engine,
    )

    with TestClient(first_app) as first, TestClient(second_app) as second:
        assert first.get("/api/v1/health/database").json()["status"] == "ok"
        assert second.get("/api/v1/health/database").json()["status"] == "ok"
        assert first.app.state.db_engine is first_engine
        assert second.app.state.db_engine is second_engine
        assert first.app.state.reader_db_engine is first_reader_engine
        assert second.app.state.reader_db_engine is second_reader_engine
        assert first.app.state.health_db_engine is first_health_engine
        assert second.app.state.health_db_engine is second_health_engine


def test_engines_are_disposed_on_shutdown(tmp_path: Path) -> None:
    application_engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    health_engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    reader_engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    disposed: list[str] = []
    event.listen(application_engine, "engine_disposed", lambda _: disposed.append("app"))
    event.listen(health_engine, "engine_disposed", lambda _: disposed.append("health"))
    event.listen(reader_engine, "engine_disposed", lambda _: disposed.append("reader"))
    app = create_app(
        make_settings(tmp_path),
        HealthProbeRegistry(default_llm_probe),
        engine_factory=lambda _: application_engine,
        reader_engine_factory=lambda _: reader_engine,
        health_engine_factory=lambda _: health_engine,
    )

    with TestClient(app) as client:
        assert client.get("/api/v1/health/database").status_code == 200

    assert disposed == ["health", "reader", "app"]


def test_connection_dependency_closes_after_handler_failure(tmp_path: Path) -> None:
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    checked_in: list[Connection] = []
    event.listen(engine, "checkin", lambda connection, _: checked_in.append(connection))
    app = create_app(
        make_settings(tmp_path),
        HealthProbeRegistry(default_llm_probe),
        engine_factory=lambda _: engine,
        health_engine_factory=sqlite_engine,
    )

    @app.get("/_test/connection")
    def fail_after_connection(_: Connection = Depends(get_connection)) -> None:
        raise RuntimeError("handler failed")

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/_test/connection")

    assert response.status_code == 500
    assert len(checked_in) == 1


def test_reader_connection_dependency_uses_distinct_engine_and_closes(
    tmp_path: Path,
) -> None:
    reader_dependency = getattr(app_db, "get_reader_connection", None)
    assert callable(reader_dependency)
    application_engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    reader_engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    checked_in: list[object] = []
    event.listen(reader_engine, "checkin", lambda connection, _: checked_in.append(connection))
    app = create_app(
        make_settings(tmp_path),
        HealthProbeRegistry(default_llm_probe),
        engine_factory=lambda _: application_engine,
        reader_engine_factory=lambda _: reader_engine,
        health_engine_factory=sqlite_engine,
    )

    @app.get("/_test/reader")
    def read(connection: Connection = Depends(reader_dependency)) -> int:
        return connection.exec_driver_sql("SELECT 1").scalar_one()

    with TestClient(app) as client:
        response = client.get("/_test/reader")

    assert response.json() == 1
    assert checked_in


def test_default_application_engine_does_not_cap_domain_statement_duration(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    calls: list[tuple[str, dict[str, object]]] = []
    sentinel = object()

    def capture_create_engine(url: str, **kwargs: object) -> object:
        calls.append((url, kwargs))
        return sentinel

    monkeypatch.setattr(app_db, "create_engine", capture_create_engine)
    settings = make_settings(tmp_path)

    assert app_db.create_engine_from_settings(settings) is sentinel
    assert calls == [
        (
            settings.database_url,
            {
                "pool_pre_ping": True,
                "connect_args": {"connect_timeout": 1},
            },
        )
    ]


def test_default_reader_engine_uses_only_reader_database_url(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    calls: list[tuple[str, dict[str, object]]] = []
    sentinel = object()

    def capture_create_engine(url: str, **kwargs: object) -> object:
        calls.append((url, kwargs))
        return sentinel

    monkeypatch.setattr(app_db, "create_engine", capture_create_engine)
    settings = make_settings(tmp_path)
    reader_factory = getattr(app_db, "create_reader_engine_from_settings", None)

    assert callable(reader_factory)
    assert reader_factory(settings) is sentinel
    assert calls == [
        (
            settings.reader_database_url,
            {
                "pool_pre_ping": True,
                "connect_args": {"connect_timeout": 1},
            },
        )
    ]


def test_default_health_engine_bounds_connect_statement_and_pool_checkout(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    calls: list[tuple[str, dict[str, object]]] = []
    sentinel = object()

    def capture_create_engine(url: str, **kwargs: object) -> object:
        calls.append((url, kwargs))
        return sentinel

    monkeypatch.setattr(app_db, "create_engine", capture_create_engine)
    settings = make_settings(tmp_path)
    health_factory = getattr(app_db, "create_health_engine_from_settings", None)

    assert health_factory is not None
    assert health_factory(settings) is sentinel
    assert calls == [
        (
            settings.database_url,
            {
                "pool_pre_ping": True,
                "pool_size": 1,
                "max_overflow": 0,
                "pool_timeout": 0.5,
                "connect_args": {
                    "connect_timeout": 1,
                    "options": "-c statement_timeout=750",
                },
            },
        )
    ]


def test_database_health_uses_one_bounded_health_pool_and_disposes_both_engines(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(health_routes, "PROBE_TIMEOUT_S", 0.2)
    application_engine = create_engine(
        "sqlite://",
        poolclass=QueuePool,
        pool_size=1,
        max_overflow=0,
        connect_args={"check_same_thread": False},
    )
    health_engine = create_engine(
        "sqlite://",
        poolclass=QueuePool,
        pool_size=1,
        max_overflow=0,
        pool_timeout=0.02,
        connect_args={"check_same_thread": False},
    )
    reader_engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
    )
    factory_calls: list[str] = []
    disposed: list[str] = []
    event.listen(application_engine, "engine_disposed", lambda _: disposed.append("app"))
    event.listen(reader_engine, "engine_disposed", lambda _: disposed.append("reader"))
    event.listen(health_engine, "engine_disposed", lambda _: disposed.append("health"))

    def application_factory(_: Settings) -> Engine:
        factory_calls.append("app")
        return application_engine

    def health_factory(_: Settings) -> Engine:
        factory_calls.append("health")
        return health_engine

    def reader_factory(_: Settings) -> Engine:
        factory_calls.append("reader")
        return reader_engine

    held_health_connection = health_engine.connect()
    try:
        app = create_app(
            make_settings(tmp_path),
            HealthProbeRegistry(default_llm_probe),
            engine_factory=application_factory,
            reader_engine_factory=reader_factory,
            health_engine_factory=health_factory,
        )
        app.state.redis_client = FakeRedis()

        with TestClient(app) as client:
            started = time.monotonic()
            first = client.get("/api/v1/health/database")
            second = client.get("/api/v1/health/database")
            elapsed = time.monotonic() - started

            assert first.json()["status"] == second.json()["status"] == "unavailable"
            assert elapsed < 0.2
            assert factory_calls == ["app", "reader", "health"]
            assert client.app.state.db_engine is application_engine
            assert client.app.state.reader_db_engine is reader_engine
            assert client.app.state.health_db_engine is health_engine
            assert "settings" not in client.app.state._state
    finally:
        held_health_connection.close()

    assert disposed == ["health", "reader", "app"]


def test_api_redis_client_has_subsecond_socket_deadlines(tmp_path: Path) -> None:
    app = create_app(
        make_settings(tmp_path),
        HealthProbeRegistry(default_llm_probe),
        engine_factory=sqlite_engine,
        health_engine_factory=sqlite_engine,
    )
    kwargs = app.state.redis_client.connection_pool.connection_kwargs
    try:
        assert kwargs["socket_connect_timeout"] == 0.5
        assert kwargs["socket_timeout"] == 0.5
    finally:
        app.state.redis_client.close()
