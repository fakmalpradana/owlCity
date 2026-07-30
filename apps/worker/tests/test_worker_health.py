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
from worker.job_repository import JobRepository, JobSnapshot
from worker.main import heartbeat_loop, request_stop, serve
from worker.queue import RedisJobQueue
from worker.runtime import JobHandler, SerialWorker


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


@pytest.mark.parametrize(
    "last_seen",
    (
        "0001-01-01T00:00:00+23:59",
        "9999-12-31T23:59:59-23:59",
    ),
)
def test_heartbeat_rejects_rfc3339_values_that_overflow_utc(
    last_seen: str,
) -> None:
    redis = FakeRedis()
    redis.values[HEARTBEAT_KEY] = json.dumps(
        {"workerId": "worker-1", "concurrency": 1, "lastSeen": last_seen}
    ).encode()
    redis.ttls[HEARTBEAT_KEY] = HEARTBEAT_TTL_S

    assert check_heartbeat(redis, now=FIXED_NOW).status == "unavailable"


class StartupRepository:
    def __init__(self, queued_ids: tuple[UUID, ...]) -> None:
        self.queued_ids = queued_ids
        self.startup_interrupt_calls = 0
        self.scoped_interrupts: list[UUID] = []

    def interrupt_running_jobs(self) -> int:
        self.startup_interrupt_calls += 1
        return 0

    def interrupt_running_job(self, job_id: UUID) -> object:
        self.scoped_interrupts.append(job_id)
        return object()

    def queued_job_ids(self) -> tuple[UUID, ...]:
        return self.queued_ids


class ServingRepository(StartupRepository):
    def __init__(self, job_id: UUID) -> None:
        super().__init__(())
        self.job_id = job_id

    def claim(self, job_id: UUID) -> JobSnapshot | None:
        assert job_id == self.job_id
        return JobSnapshot(job_id, "import", None, "running", 0, "running", False)

    def is_cancellation_requested(self, job_id: UUID) -> bool:
        assert job_id == self.job_id
        return False


class OneJobQueue:
    def __init__(self, job_id: UUID) -> None:
        self.job_id = job_id
        self.dequeue_calls = 0

    async def dequeue(self, timeout_s: int = 5) -> UUID:
        del timeout_s
        self.dequeue_calls += 1
        if self.dequeue_calls > 1:
            raise AssertionError("dequeued after persistent stop")
        return self.job_id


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
async def test_heartbeat_loop_retries_after_transient_redis_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FlakyRedis(FakeAsyncRedis):
        def __init__(self) -> None:
            super().__init__()
            self.attempts = 0

        async def set(self, key: str, value: str, *, ex: int) -> None:
            self.attempts += 1
            if self.attempts == 1:
                raise RedisConnectionError("temporary")
            await super().set(key, value, ex=ex)

    intervals: list[int] = []

    async def two_intervals_then_stop(interval: int) -> None:
        intervals.append(interval)
        if len(intervals) == 2:
            raise asyncio.CancelledError

    redis = FlakyRedis()
    monkeypatch.setattr(asyncio, "sleep", two_intervals_then_stop)

    with pytest.raises(asyncio.CancelledError):
        await heartbeat_loop(redis, "worker-1", lambda: FIXED_NOW)

    assert redis.attempts == 2
    assert intervals == [10, 10]
    assert HEARTBEAT_KEY in redis.values


@pytest.mark.anyio
async def test_sigterm_stop_is_persistent_when_handler_consumes_cancellation() -> None:
    job_id = uuid4()
    repository = ServingRepository(job_id)
    queue = OneJobQueue(job_id)
    redis = FakeAsyncRedis()
    handler_started = asyncio.Event()

    async def consume_cancellation(snapshot, job_repository) -> None:
        del snapshot, job_repository
        handler_started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            return

    worker = SerialWorker(
        cast(RedisJobQueue, queue),
        cast(JobRepository, repository),
        {"import": cast(JobHandler, consume_cancellation)},
    )
    stop = asyncio.Event()
    serving = asyncio.create_task(
        serve(
            worker,
            cast(JobRepository, repository),
            redis,
            stop=stop,
            worker_id="worker-1",
            now=lambda: FIXED_NOW,
        )
    )
    await handler_started.wait()

    request_stop(stop, serving)
    await serving

    assert stop.is_set()
    assert repository.startup_interrupt_calls == 1
    assert repository.scoped_interrupts == [job_id]
    assert queue.dequeue_calls == 1
    assert json.loads(redis.values[HEARTBEAT_KEY])["concurrency"] == 1


@pytest.mark.anyio
async def test_external_serve_cancellation_propagates_and_interrupts_only_last_job() -> (
    None
):
    job_id = uuid4()
    repository = ServingRepository(job_id)
    queue = OneJobQueue(job_id)
    handler_started = asyncio.Event()

    async def propagate_cancellation(snapshot, job_repository) -> None:
        del snapshot, job_repository
        handler_started.set()
        await asyncio.Event().wait()

    worker = SerialWorker(
        cast(RedisJobQueue, queue),
        cast(JobRepository, repository),
        {"import": cast(JobHandler, propagate_cancellation)},
    )
    stop = asyncio.Event()
    serving = asyncio.create_task(
        serve(
            worker,
            cast(JobRepository, repository),
            FakeAsyncRedis(),
            stop=stop,
            worker_id="worker-1",
            now=lambda: FIXED_NOW,
        )
    )
    await handler_started.wait()
    serving.cancel()
    with pytest.raises(asyncio.CancelledError):
        await serving

    assert stop.is_set() is False
    assert repository.startup_interrupt_calls == 1
    assert repository.scoped_interrupts == [job_id]
    assert queue.dequeue_calls == 1
