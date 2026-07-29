from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.health_contracts import HealthComponent, HealthProbeRegistry, default_llm_probe
from app.main import create_app
from app.settings import Settings


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    settings = Settings(
        storage_root=tmp_path,
        database_url="sqlite://",
        migration_database_url="postgresql+psycopg://migration.example/owlcity",
        redis_url="redis://redis.invalid:6379/0",
        allowed_origins=("http://localhost:3000",),
        ollama_base_url="http://ollama.invalid:11434",
        ollama_model="qwen2.5:3b",
        worker_heartbeat_ttl_s=30,
    )
    return TestClient(create_app(settings, HealthProbeRegistry(default_llm_probe)))


def test_health_routes_are_get_only(client: TestClient) -> None:
    for path in (
        "/api/v1/health",
        "/api/v1/health/database",
        "/api/v1/health/worker",
        "/api/v1/health/llm",
    ):
        assert client.get(path).status_code == 200
        assert client.post(path).status_code == 405


def test_llm_degradation_does_not_fail_api_health(client: TestClient) -> None:
    llm = client.get("/api/v1/health/llm").json()
    overall = client.get("/api/v1/health").json()
    assert llm["status"] == "degraded"
    assert overall["status"] == "ok"
    assert "ollama pull qwen2.5:3b" in llm["detail"]


def test_database_failure_is_visible_without_failing_the_health_route(tmp_path: Path) -> None:
    settings = Settings(
        storage_root=tmp_path,
        database_url=f"sqlite:///{tmp_path / 'missing' / 'health.db'}",
        migration_database_url="postgresql+psycopg://migration.example/owlcity",
        redis_url="redis://redis.invalid:6379/0",
        allowed_origins=("http://localhost:3000",),
        ollama_base_url="http://ollama.invalid:11434",
        ollama_model="qwen2.5:3b",
        worker_heartbeat_ttl_s=30,
    )
    client = TestClient(create_app(settings, HealthProbeRegistry(default_llm_probe)))

    database = client.get("/api/v1/health/database")
    overall = client.get("/api/v1/health")

    assert database.status_code == 200
    assert database.json()["status"] == "unavailable"
    assert overall.json()["status"] == "degraded"


def test_health_uses_injected_llm_probe_and_emits_correlation_id(tmp_path: Path) -> None:
    async def available_llm() -> HealthComponent:
        return HealthComponent(
            service="llm",
            status="ok",
            detail="LLM tersedia",
            checked_at=datetime.now(UTC),
        )

    settings = Settings(
        storage_root=tmp_path,
        database_url="sqlite://",
        migration_database_url="postgresql+psycopg://migration.example/owlcity",
        redis_url="redis://redis.invalid:6379/0",
        allowed_origins=("http://localhost:3000",),
        ollama_base_url="http://ollama.invalid:11434",
        ollama_model="qwen2.5:3b",
        worker_heartbeat_ttl_s=30,
    )
    injected_client = TestClient(create_app(settings, HealthProbeRegistry(available_llm)))

    response = injected_client.get(
        "/api/v1/health/llm",
        headers={"Origin": "http://localhost:3000", "X-Correlation-ID": "test-request"},
    )

    assert response.json()["status"] == "ok"
    assert response.headers["X-Correlation-ID"] == "test-request"
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"
