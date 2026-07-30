import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import cast
from uuid import UUID, uuid4

import pytest
from app import queue as api_queue
from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.pool import StaticPool
from worker.job_repository import JobRepository
from worker.queue import RedisJobQueue
from worker.runtime import JobHandler, SerialWorker


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def engine() -> AsyncIterator[Engine]:
    database = create_engine(
        "sqlite+pysqlite://",
        poolclass=StaticPool,
    )
    with database.begin() as connection:
        connection.exec_driver_sql("ATTACH DATABASE ':memory:' AS app")
        connection.exec_driver_sql(
            """
            CREATE TABLE app.job (
                job_id TEXT PRIMARY KEY,
                type TEXT NOT NULL,
                dataset_id TEXT,
                status TEXT NOT NULL,
                progress INTEGER NOT NULL CHECK (progress BETWEEN 0 AND 100),
                phase TEXT NOT NULL,
                message TEXT NOT NULL,
                input_metadata JSON NOT NULL DEFAULT '{}',
                output_metadata JSON NOT NULL DEFAULT '{}',
                error JSON,
                cancellation_requested BOOLEAN NOT NULL DEFAULT 0,
                retry_of_job_id TEXT,
                created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                started_at TIMESTAMP,
                finished_at TIMESTAMP
            )
            """
        )
        connection.exec_driver_sql(
            """
            CREATE TABLE app.job_event (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN ('snapshot', 'progress', 'terminal')),
                status TEXT NOT NULL,
                progress INTEGER NOT NULL CHECK (progress BETWEEN 0 AND 100),
                phase TEXT NOT NULL,
                message TEXT NOT NULL,
                error JSON,
                created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (job_id) REFERENCES job(job_id) ON DELETE CASCADE
            )
            """
        )
    yield database
    database.dispose()


@pytest.fixture
def repository(engine: Engine) -> JobRepository:
    return JobRepository(engine)


@pytest.fixture
def queued_job_id(engine: Engine) -> UUID:
    job_id = uuid4()
    insert_job(engine, job_id)
    return job_id


def insert_job(
    engine: Engine,
    job_id: UUID,
    *,
    job_type: str = "import",
    status: str = "queued",
    cancellation_requested: bool = False,
) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                """
                INSERT INTO app.job (
                    job_id, type, status, progress, phase, message,
                    cancellation_requested
                ) VALUES (
                    :job_id, :job_type, :status, 0, 'queued', 'Menunggu',
                    :cancellation_requested
                )
                """
            ),
            {
                "job_id": job_id.hex,
                "job_type": job_type,
                "status": status,
                "cancellation_requested": cancellation_requested,
            },
        )


def job_status(engine: Engine, job_id: UUID) -> str:
    with engine.connect() as connection:
        return cast(
            str,
            connection.execute(
                text("SELECT status FROM app.job WHERE job_id = :job_id"),
                {"job_id": job_id.hex},
            ).scalar_one(),
        )


class MemoryQueue:
    def __init__(self) -> None:
        self._jobs: list[UUID] = []

    async def push(self, job_id: UUID) -> None:
        self._jobs.append(job_id)

    async def dequeue(self, timeout_s: int = 5) -> UUID | None:
        del timeout_s
        return self._jobs.pop(0) if self._jobs else None


@dataclass
class RuntimeFixture:
    queue: MemoryQueue
    worker: SerialWorker
    handler_calls: list[UUID]


@pytest.fixture
def runtime(repository: JobRepository) -> RuntimeFixture:
    queue = MemoryQueue()
    handler_calls: list[UUID] = []

    async def handle(snapshot, job_repository) -> None:
        del job_repository
        handler_calls.append(snapshot.job_id)

    worker = SerialWorker(
        cast(RedisJobQueue, queue),
        repository,
        {"import": cast(JobHandler, handle)},
    )
    return RuntimeFixture(queue, worker, handler_calls)


@pytest.mark.anyio
async def test_duplicate_redis_delivery_claims_job_once(
    runtime: RuntimeFixture, queued_job_id: UUID
) -> None:
    await runtime.queue.push(queued_job_id)
    await runtime.queue.push(queued_job_id)

    assert await runtime.worker.run_once() is True
    assert await runtime.worker.run_once() is True
    assert runtime.handler_calls == [queued_job_id]


def test_transition_updates_job_and_event_in_one_transaction(
    repository: JobRepository, queued_job_id: UUID
) -> None:
    claimed = repository.claim(queued_job_id)
    assert claimed is not None

    completed = repository.transition(
        claimed.job_id, "completed", 100, "completed", "Selesai"
    )
    events = repository.events_after(claimed.job_id, 0)

    assert completed.status == "completed"
    assert [event.kind for event in events] == ["progress", "terminal"]
    assert events[-1].message == "Selesai"


def test_transition_rolls_back_job_when_event_insert_fails(
    engine: Engine, repository: JobRepository, queued_job_id: UUID
) -> None:
    assert repository.claim(queued_job_id) is not None
    with engine.begin() as connection:
        connection.exec_driver_sql(
            """
            CREATE TRIGGER app.reject_terminal
            BEFORE INSERT ON job_event
            WHEN NEW.kind = 'terminal'
            BEGIN
                SELECT RAISE(ABORT, 'terminal event rejected');
            END
            """
        )

    with pytest.raises(IntegrityError, match="terminal event rejected"):
        repository.transition(
            queued_job_id, "completed", 100, "completed", "Selesai"
        )

    assert job_status(engine, queued_job_id) == "running"
    assert [event.kind for event in repository.events_after(queued_job_id, 0)] == [
        "progress"
    ]


def test_illegal_transition_changes_neither_job_nor_events(
    engine: Engine, repository: JobRepository, queued_job_id: UUID
) -> None:
    with pytest.raises(ValueError, match="queued -> completed"):
        repository.transition(
            queued_job_id, "completed", 100, "completed", "Tidak sah"
        )

    assert job_status(engine, queued_job_id) == "queued"
    assert repository.events_after(queued_job_id, 0) == ()


def test_interrupt_running_jobs_is_atomic_and_repeatable(
    engine: Engine, repository: JobRepository, queued_job_id: UUID
) -> None:
    running_job_id = uuid4()
    insert_job(engine, running_job_id, status="running")

    assert repository.interrupt_running_jobs() == 1
    assert job_status(engine, running_job_id) == "interrupted"
    assert job_status(engine, queued_job_id) == "queued"
    interrupted_events = repository.events_after(running_job_id, 0)
    assert [event.kind for event in interrupted_events] == ["terminal"]
    assert interrupted_events[0].error == {
        "code": "WORKER_INTERRUPTED",
        "retryEligible": True,
    }
    assert repository.interrupt_running_jobs() == 0


def test_interrupt_running_job_never_changes_another_workers_row(
    engine: Engine, repository: JobRepository
) -> None:
    this_worker_job_id = uuid4()
    other_worker_job_id = uuid4()
    completed_job_id = uuid4()
    insert_job(engine, this_worker_job_id, status="running")
    insert_job(engine, other_worker_job_id, status="running")
    insert_job(engine, completed_job_id, status="completed")

    interrupted = repository.interrupt_running_job(this_worker_job_id)

    assert interrupted is not None
    assert job_status(engine, this_worker_job_id) == "interrupted"
    assert job_status(engine, other_worker_job_id) == "running"
    assert repository.events_after(other_worker_job_id, 0) == ()
    assert repository.interrupt_running_job(completed_job_id) is None
    assert job_status(engine, completed_job_id) == "completed"


def test_queued_job_recovery_query_is_read_only_and_deterministic(
    engine: Engine, repository: JobRepository, queued_job_id: UUID
) -> None:
    second_job_id = uuid4()
    insert_job(engine, second_job_id)
    insert_job(engine, uuid4(), status="completed")

    assert repository.queued_job_ids() == tuple(sorted((queued_job_id, second_job_id)))
    assert repository.queued_job_ids() == tuple(sorted((queued_job_id, second_job_id)))
    assert job_status(engine, queued_job_id) == "queued"
    assert job_status(engine, second_job_id) == "queued"


def test_cancellation_requested_reads_durable_flag(
    engine: Engine, repository: JobRepository, queued_job_id: UUID
) -> None:
    assert repository.is_cancellation_requested(queued_job_id) is False
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE app.job SET cancellation_requested = true "
                "WHERE job_id = :job_id"
            ),
            {"job_id": queued_job_id.hex},
        )
    assert repository.is_cancellation_requested(queued_job_id) is True


@pytest.mark.anyio
async def test_cancellation_is_checked_before_handler_dispatch(
    engine: Engine, repository: JobRepository
) -> None:
    job_id = uuid4()
    insert_job(engine, job_id, cancellation_requested=True)
    queue = MemoryQueue()
    await queue.push(job_id)
    handler_calls: list[UUID] = []

    async def handle(snapshot, job_repository) -> None:
        del job_repository
        handler_calls.append(snapshot.job_id)

    worker = SerialWorker(
        cast(RedisJobQueue, queue),
        repository,
        {"import": cast(JobHandler, handle)},
    )

    assert await worker.run_once() is True
    assert handler_calls == []
    assert job_status(engine, job_id) == "cancelled"
    assert [event.kind for event in repository.events_after(job_id, 0)] == [
        "progress",
        "terminal",
    ]


@pytest.mark.anyio
async def test_missing_handler_records_non_retryable_failure(
    engine: Engine, repository: JobRepository, queued_job_id: UUID
) -> None:
    queue = MemoryQueue()
    await queue.push(queued_job_id)
    worker = SerialWorker(cast(RedisJobQueue, queue), repository, {})

    assert await worker.run_once() is True
    assert job_status(engine, queued_job_id) == "failed"
    event = repository.events_after(queued_job_id, 0)[-1]
    assert event.kind == "terminal"
    assert event.error == {
        "code": "JOB_HANDLER_MISSING",
        "retryEligible": False,
    }


@pytest.mark.anyio
async def test_empty_queue_reports_no_work(
    repository: JobRepository,
) -> None:
    worker = SerialWorker(cast(RedisJobQueue, MemoryQueue()), repository, {})
    assert await worker.run_once() is False


@pytest.mark.anyio
async def test_handler_exception_records_generic_terminal_failure(
    engine: Engine, repository: JobRepository, queued_job_id: UUID
) -> None:
    queue = MemoryQueue()
    await queue.push(queued_job_id)

    async def fail(snapshot, job_repository) -> None:
        del snapshot, job_repository
        raise RuntimeError("database-password=do-not-persist")

    worker = SerialWorker(
        cast(RedisJobQueue, queue),
        repository,
        {"import": cast(JobHandler, fail)},
    )

    assert await worker.run_once() is True
    assert job_status(engine, queued_job_id) == "failed"
    events = repository.events_after(queued_job_id, 0)
    assert [event.kind for event in events] == ["progress", "terminal"]
    assert events[-1].message == "Pekerjaan gagal diproses."
    assert events[-1].error == {
        "code": "JOB_HANDLER_FAILED",
        "retryEligible": True,
    }
    assert "do-not-persist" not in str(events[-1])


@pytest.mark.anyio
async def test_handler_cancellation_propagates_without_terminal_event(
    engine: Engine, repository: JobRepository, queued_job_id: UUID
) -> None:
    queue = MemoryQueue()
    await queue.push(queued_job_id)

    async def cancel(snapshot, job_repository) -> None:
        del snapshot, job_repository
        raise asyncio.CancelledError

    worker = SerialWorker(
        cast(RedisJobQueue, queue),
        repository,
        {"import": cast(JobHandler, cancel)},
    )

    with pytest.raises(asyncio.CancelledError):
        await worker.run_once()

    assert worker.last_claimed_job_id == queued_job_id
    assert job_status(engine, queued_job_id) == "running"
    assert [event.kind for event in repository.events_after(queued_job_id, 0)] == [
        "progress"
    ]


@pytest.mark.anyio
async def test_serial_worker_prevents_overlapping_run_once_handlers(
    engine: Engine, repository: JobRepository, queued_job_id: UUID
) -> None:
    second_job_id = uuid4()
    insert_job(engine, second_job_id)
    queue = MemoryQueue()
    await queue.push(queued_job_id)
    await queue.push(second_job_id)
    first_started = asyncio.Event()
    release_first = asyncio.Event()
    handler_calls: list[UUID] = []
    active_handlers = 0
    max_active_handlers = 0

    async def handle(snapshot, job_repository) -> None:
        nonlocal active_handlers, max_active_handlers
        active_handlers += 1
        max_active_handlers = max(max_active_handlers, active_handlers)
        handler_calls.append(snapshot.job_id)
        if snapshot.job_id == queued_job_id:
            first_started.set()
            await release_first.wait()
        await asyncio.sleep(0)
        job_repository.transition(
            snapshot.job_id, "completed", 100, "completed", "Selesai"
        )
        active_handlers -= 1

    worker = SerialWorker(
        cast(RedisJobQueue, queue),
        repository,
        {"import": cast(JobHandler, handle)},
    )
    first = asyncio.create_task(worker.run_once())
    await first_started.wait()
    second = asyncio.create_task(worker.run_once())
    try:
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(asyncio.shield(second), timeout=0.02)
        assert handler_calls == [queued_job_id]
        assert max_active_handlers == 1
    finally:
        release_first.set()
        await asyncio.gather(first, second)

    assert handler_calls == [queued_job_id, second_job_id]
    assert max_active_handlers == 1


class FakeAsyncRedis:
    def __init__(
        self, *responses: tuple[bytes, bytes] | None
    ) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[str, float]] = []

    async def blpop(
        self, key: str, timeout: float
    ) -> tuple[bytes, bytes] | None:
        self.calls.append((key, timeout))
        return self.responses.pop(0) if self.responses else None


@pytest.mark.anyio
async def test_worker_queue_decodes_uuid_from_bound_redis_list() -> None:
    job_id = uuid4()
    redis = FakeAsyncRedis((b"owlcity:jobs", str(job_id).encode()))
    queue = RedisJobQueue(redis)

    assert await queue.dequeue(timeout_s=3) == job_id
    assert redis.calls == [("owlcity:jobs", 3)]


@pytest.mark.anyio
async def test_worker_queue_timeout_returns_none() -> None:
    queue = RedisJobQueue(FakeAsyncRedis(None))
    assert await queue.dequeue() is None


@pytest.mark.anyio
async def test_worker_queue_discards_malformed_payload_without_busy_loop() -> None:
    redis = FakeAsyncRedis((b"owlcity:jobs", b"\xff"), None)
    queue = RedisJobQueue(redis)

    assert await queue.dequeue(timeout_s=2) is None
    assert len(redis.calls) == 2
    assert 0 < redis.calls[-1][1] <= redis.calls[0][1] == 2


@pytest.mark.anyio
async def test_worker_queue_reaches_valid_uuid_after_poison_payload() -> None:
    job_id = uuid4()
    redis = FakeAsyncRedis(
        (b"owlcity:jobs", b"not-a-uuid"),
        (b"owlcity:jobs", str(job_id).encode()),
    )
    queue = RedisJobQueue(redis)

    assert await queue.dequeue(timeout_s=2) == job_id
    assert len(redis.calls) == 2
    assert 0 < redis.calls[-1][1] <= redis.calls[0][1] == 2


class FakeSyncRedis:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def rpush(self, key: str, value: str) -> None:
        self.calls.append((key, value))


def test_api_enqueue_writes_uuid_to_bound_redis_list(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    redis = FakeSyncRedis()
    redis_urls: list[str] = []
    monkeypatch.setenv("STORAGE_ROOT", str(tmp_path))
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+psycopg://owlcity_api:secret@db:5432/citydb",
    )
    monkeypatch.setenv(
        "READER_DATABASE_URL",
        "postgresql+psycopg://owlcity_reader:secret@db:5432/citydb",
    )
    monkeypatch.setenv("REDIS_URL", "redis://redis:6379/0")
    monkeypatch.setenv("ALLOWED_ORIGINS", "http://localhost:3000")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://host.docker.internal:11434")
    monkeypatch.setenv("OLLAMA_MODEL", "qwen2.5:3b")
    monkeypatch.setenv("WORKER_HEARTBEAT_TTL_S", "30")

    def from_url(url: str) -> FakeSyncRedis:
        redis_urls.append(url)
        return redis

    monkeypatch.setattr(api_queue.Redis, "from_url", from_url)
    job_id = uuid4()

    api_queue.enqueue(job_id)

    assert redis_urls == ["redis://redis:6379/0"]
    assert redis.calls == [("owlcity:jobs", str(job_id))]


class InspectingPublisher:
    def __init__(
        self,
        engine: Engine,
        order: list[str],
        *,
        failure: Exception | None = None,
    ) -> None:
        self._engine = engine
        self._order = order
        self._failure = failure
        self.persisted_status: str | None = None
        self.persisted_events: list[dict[str, object]] = []

    def rpush(self, key: str, value: str) -> None:
        self._order.append("publish")
        assert key == "owlcity:jobs"
        with self._engine.connect() as connection:
            self.persisted_status = cast(
                str,
                connection.execute(
                    text("SELECT status FROM app.job WHERE job_id = :job_id"),
                    {"job_id": UUID(value).hex},
                ).scalar_one(),
            )
            self.persisted_events = [
                dict(row)
                for row in connection.execute(
                    text(
                        """
                        SELECT event_id, kind, status, progress, phase, message, error
                        FROM app.job_event
                        WHERE job_id = :job_id
                        ORDER BY event_id
                        """
                    ),
                    {"job_id": UUID(value).hex},
                ).mappings()
            ]
        if self._failure is not None:
            raise self._failure


def test_persist_and_enqueue_commits_complete_job_before_publish(
    engine: Engine,
) -> None:
    order: list[str] = []
    event.listen(engine, "commit", lambda connection: order.append("commit"))
    publisher = InspectingPublisher(engine, order)
    job_id = uuid4()

    api_queue.persist_and_enqueue_job(
        engine,
        publisher,
        job_id=job_id,
        job_type="import",
        input_metadata={"uploadId": "upload-1"},
    )

    assert order == ["commit", "publish"]
    assert publisher.persisted_status == "queued"
    assert publisher.persisted_events == [
        {
            "event_id": 1,
            "kind": "snapshot",
            "status": "queued",
            "progress": 0,
            "phase": "queued",
            "message": "Menunggu untuk diproses.",
            "error": None,
        }
    ]
    with engine.connect() as connection:
        row = (
            connection.execute(
                text(
                    """
                    SELECT type, dataset_id, status, progress, phase, message,
                           input_metadata, output_metadata, error,
                           cancellation_requested, retry_of_job_id, created_at,
                           started_at, finished_at
                    FROM app.job
                    WHERE job_id = :job_id
                    """
                ),
                {"job_id": job_id.hex},
            )
            .mappings()
            .one()
        )
    assert row["type"] == "import"
    assert row["dataset_id"] is None
    assert row["status"] == "queued"
    assert row["progress"] == 0
    assert row["phase"] == "queued"
    assert row["message"] == "Menunggu untuk diproses."
    assert json.loads(row["input_metadata"]) == {"uploadId": "upload-1"}
    assert json.loads(row["output_metadata"]) == {}
    assert row["error"] is None
    assert row["cancellation_requested"] == 0
    assert row["retry_of_job_id"] is None
    assert row["created_at"] is not None
    assert row["started_at"] is None
    assert row["finished_at"] is None


def test_persist_and_enqueue_rolls_back_job_when_snapshot_insert_fails(
    engine: Engine,
) -> None:
    with engine.begin() as connection:
        connection.exec_driver_sql(
            """
            CREATE TRIGGER app.reject_snapshot
            BEFORE INSERT ON job_event
            WHEN NEW.kind = 'snapshot'
            BEGIN
                SELECT RAISE(ABORT, 'snapshot event rejected');
            END
            """
        )
    order: list[str] = []
    publisher = InspectingPublisher(engine, order)
    job_id = uuid4()

    with pytest.raises(IntegrityError, match="snapshot event rejected"):
        api_queue.persist_and_enqueue_job(
            engine,
            publisher,
            job_id=job_id,
            job_type="inspect",
        )

    assert order == []
    with engine.connect() as connection:
        assert connection.scalar(
            text("SELECT count(*) FROM app.job WHERE job_id = :job_id"),
            {"job_id": job_id.hex},
        ) == 0
        assert connection.scalar(
            text("SELECT count(*) FROM app.job_event WHERE job_id = :job_id"),
            {"job_id": job_id.hex},
        ) == 0


def test_enqueue_failure_leaves_committed_queued_job_recoverable(
    engine: Engine,
) -> None:
    order: list[str] = []
    event.listen(engine, "commit", lambda connection: order.append("commit"))
    publisher = InspectingPublisher(
        engine,
        order,
        failure=ConnectionError("redis unavailable"),
    )
    job_id = uuid4()

    with pytest.raises(ConnectionError, match="redis unavailable"):
        api_queue.persist_and_enqueue_job(
            engine,
            publisher,
            job_id=job_id,
            job_type="validate",
        )

    assert order == ["commit", "publish"]
    assert publisher.persisted_status == "queued"
    assert [event["kind"] for event in publisher.persisted_events] == ["snapshot"]
    assert job_status(engine, job_id) == "queued"


def test_initial_snapshot_is_the_first_resumable_event(
    engine: Engine,
) -> None:
    job_id = uuid4()
    api_queue.persist_and_enqueue_job(
        engine,
        FakeSyncRedis(),
        job_id=job_id,
        job_type="validate",
    )
    repository = JobRepository(engine)

    initial = repository.events_after(job_id, 0)
    claimed = repository.claim(job_id)
    resumed = repository.events_after(job_id, initial[0].event_id)

    assert claimed is not None
    assert [event.kind for event in initial] == ["snapshot"]
    assert [event.kind for event in resumed] == ["progress"]
    assert resumed[0].event_id > initial[0].event_id
