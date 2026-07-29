import asyncio
import json
from datetime import UTC, datetime, timedelta
from typing import cast
from uuid import UUID, uuid4

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from worker.healthcheck import (
    HEARTBEAT_KEY,
    HEARTBEAT_TTL_S,
    check_heartbeat,
    write_heartbeat,
)
from worker.main import heartbeat_loop, serve
from worker.runtime import SerialWorker


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class FakeRedis:
    def __init__(self) -> None:
        self.values: dict[str, bytes] = {}
        self.ttls: dict[str, int] = {}
        self.pushes: list[tuple[str, str]] = []

    def set(self, key: str, value: str, *, ex: int) -> None:
        self.values[key] = value.encode()
        self.ttls[key] = ex

    def get(self, key: str) -> bytes | None:
        return self.values.get(key)

    def ttl(self, key: str) -> int:
        return self.ttls.get(key, -2)

    async def rpush(self, key: str, value: str) -> None:
        self.pushes.append((key, value))


FIXED_NOW = datetime(2026, 7, 29, 8, 30, tzinfo=UTC)


def test_heartbeat_writes_exact_json_key_and_ttl() -> None:
    redis = FakeRedis()

    write_heartbeat(redis, "worker-1", concurrency=1, now=FIXED_NOW)

    assert set(redis.values) == {HEARTBEAT_KEY}
    assert json.loads(redis.values[HEARTBEAT_KEY]) == {
        "workerId": "worker-1",
        "concurrency": 1,
        "lastSeen": "2026-07-29T08:30:00Z",
    }
    assert redis.ttls == {HEARTBEAT_KEY: HEARTBEAT_TTL_S}


def test_heartbeat_requires_serial_worker_and_exact_age_boundary() -> None:
    redis = FakeRedis()
    write_heartbeat(redis, "worker-1", concurrency=1, now=FIXED_NOW)

    assert check_heartbeat(redis, now=FIXED_NOW + timedelta(seconds=30)).status == "ok"

    write_heartbeat(redis, "worker-2", concurrency=2, now=FIXED_NOW)
    assert (
        check_heartbeat(redis, now=FIXED_NOW + timedelta(seconds=30)).status
        == "unavailable"
    )


@pytest.mark.parametrize(
    "payload",
    (
        b"not-json",
        b"[]",
        b'{"workerId":"worker-1","concurrency":1}',
        b'{"workerId":"worker-1","concurrency":1,"lastSeen":"2026-07-29T08:30:00Z","extra":1}',
        b'{"workerId":"","concurrency":1,"lastSeen":"2026-07-29T08:30:00Z"}',
        b'{"workerId":1,"concurrency":1,"lastSeen":"2026-07-29T08:30:00Z"}',
        b'{"workerId":"worker-1","concurrency":true,"lastSeen":"2026-07-29T08:30:00Z"}',
        b'{"workerId":"worker-1","concurrency":1,"lastSeen":"2026-07-29 08:30:00"}',
    ),
)
def test_heartbeat_rejects_malformed_or_non_exact_payload(payload: bytes) -> None:
    redis = FakeRedis()
    redis.values[HEARTBEAT_KEY] = payload
    redis.ttls[HEARTBEAT_KEY] = HEARTBEAT_TTL_S

    assert check_heartbeat(redis, now=FIXED_NOW).status == "unavailable"


@pytest.mark.parametrize(
    ("last_seen", "ttl"),
    (
        (FIXED_NOW - timedelta(seconds=30, microseconds=1), HEARTBEAT_TTL_S),
        (FIXED_NOW + timedelta(microseconds=1), HEARTBEAT_TTL_S),
        (FIXED_NOW, -1),
        (FIXED_NOW, HEARTBEAT_TTL_S + 1),
    ),
)
def test_heartbeat_rejects_invalid_age_or_expiry(last_seen: datetime, ttl: int) -> None:
    redis = FakeRedis()
    write_heartbeat(redis, "worker-1", concurrency=1, now=last_seen)
    redis.ttls[HEARTBEAT_KEY] = ttl

    assert check_heartbeat(redis, now=FIXED_NOW).status == "unavailable"


def test_heartbeat_reports_native_redis_connection_failure_as_unavailable() -> None:
    class UnavailableRedis(FakeRedis):
        def get(self, key: str) -> bytes | None:
            raise RedisConnectionError("redis-password=do-not-return")

    assert check_heartbeat(UnavailableRedis(), now=FIXED_NOW).status == "unavailable"


def test_heartbeat_rejects_a_naive_injected_clock() -> None:
    redis = FakeRedis()
    write_heartbeat(redis, "worker-1", concurrency=1, now=FIXED_NOW)

    assert (
        check_heartbeat(redis, now=FIXED_NOW.replace(tzinfo=None)).status
        == "unavailable"
    )


class StartupRepository:
    def __init__(self, queued_ids: tuple[UUID, ...]) -> None:
        self.queued_ids = queued_ids
        self.interrupt_calls = 0

    def interrupt_running_jobs(self) -> int:
        self.interrupt_calls += 1
        return 0

    def queued_job_ids(self) -> tuple[UUID, ...]:
        return self.queued_ids


class CancellingWorker:
    def __init__(self) -> None:
        self.run_calls = 0

    async def run_once(self) -> bool:
        self.run_calls += 1
        await asyncio.sleep(0)
        raise asyncio.CancelledError


class FakeAsyncRedis(FakeRedis):
    async def set(self, key: str, value: str, *, ex: int) -> None:
        self.values[key] = value.encode()
        self.ttls[key] = ex


@pytest.mark.anyio
async def test_heartbeat_loop_uses_ten_second_interval(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    intervals: list[int] = []

    async def stop_after_first_write(interval: int) -> None:
        intervals.append(interval)
        raise asyncio.CancelledError

    monkeypatch.setattr(asyncio, "sleep", stop_after_first_write)
    with pytest.raises(asyncio.CancelledError):
        await heartbeat_loop(FakeAsyncRedis(), "worker-1", lambda: FIXED_NOW)

    assert intervals == [10]


@pytest.mark.anyio
async def test_serve_recovers_queued_jobs_starts_heartbeat_and_preserves_cancellation() -> (
    None
):
    queued_ids = (uuid4(), uuid4())
    repository = StartupRepository(queued_ids)
    redis = FakeAsyncRedis()
    worker = CancellingWorker()

    with pytest.raises(asyncio.CancelledError):
        await serve(
            cast(SerialWorker, worker),
            cast(object, repository),
            cast(object, redis),
            worker_id="worker-1",
            now=lambda: FIXED_NOW,
        )

    assert repository.interrupt_calls == 2
    assert redis.pushes == [
        ("owlcity:jobs", str(queued_ids[0])),
        ("owlcity:jobs", str(queued_ids[1])),
    ]
    assert worker.run_calls == 1
    assert json.loads(redis.values[HEARTBEAT_KEY])["concurrency"] == 1


@pytest.mark.anyio
async def test_serve_does_not_replace_cancellation_when_interrupt_cleanup_fails() -> None:
    class FailingCleanupRepository(StartupRepository):
        def interrupt_running_jobs(self) -> int:
            self.interrupt_calls += 1
            if self.interrupt_calls == 2:
                raise RuntimeError("database unavailable")
            return 0

    repository = FailingCleanupRepository(())

    with pytest.raises(asyncio.CancelledError):
        await serve(
            cast(SerialWorker, CancellingWorker()),
            cast(object, repository),
            cast(object, FakeAsyncRedis()),
            worker_id="worker-1",
            now=lambda: FIXED_NOW,
        )
