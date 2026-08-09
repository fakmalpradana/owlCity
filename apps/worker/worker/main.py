import asyncio
import os
import signal
import socket
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime
from typing import Protocol

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import create_engine

from worker.handlers import build_handlers
from worker.healthcheck import HEARTBEAT_KEY, HEARTBEAT_TTL_S, heartbeat_payload
from worker.job_repository import JobRepository
from worker.queue import BLOCK_TIMEOUT_S, JOB_QUEUE_KEY, RedisJobQueue
from worker.runtime import SerialWorker

HEARTBEAT_INTERVAL_S = 10


class AsyncRedis(Protocol):
    async def set(self, key: str, value: str, *, ex: int) -> object: ...

    async def rpush(self, key: str, value: str) -> object: ...


async def heartbeat_loop(
    redis: AsyncRedis,
    worker_id: str,
    now: Callable[[], datetime],
) -> None:
    while True:
        try:
            await redis.set(
                HEARTBEAT_KEY,
                heartbeat_payload(worker_id, 1, now()),
                ex=HEARTBEAT_TTL_S,
            )
        except RedisError:
            pass
        await asyncio.sleep(HEARTBEAT_INTERVAL_S)


def request_stop(stop: asyncio.Event, task: asyncio.Task[object]) -> None:
    stop.set()
    task.cancel()


async def serve(
    worker: SerialWorker,
    repository: JobRepository,
    redis: AsyncRedis,
    *,
    stop: asyncio.Event,
    worker_id: str,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> None:
    repository.interrupt_running_jobs()
    for job_id in repository.queued_job_ids():
        await redis.rpush(JOB_QUEUE_KEY, str(job_id))

    heartbeat = asyncio.create_task(heartbeat_loop(redis, worker_id, now))
    try:
        while not stop.is_set():
            try:
                await worker.run_once()
            except RedisError:
                # A Redis restart must not end the worker. Jobs already in
                # app.job survive it, and queued_job_ids() replays them on the
                # next start; dying here would need systemd to notice instead.
                await asyncio.sleep(1)
    finally:
        heartbeat.cancel()
        with suppress(asyncio.CancelledError, Exception):
            await heartbeat
        if worker.last_claimed_job_id is not None:
            with suppress(Exception):
                repository.interrupt_running_job(worker.last_claimed_job_id)


async def async_main() -> None:
    if os.environ.get("WORKER_CONCURRENCY") != "1":
        raise RuntimeError("WORKER_CONCURRENCY must be exactly 1")

    engine = create_engine(os.environ["DATABASE_URL"], pool_pre_ping=True)
    redis = Redis.from_url(
        os.environ["REDIS_URL"],
        socket_connect_timeout=3,
        # Must exceed the BLPOP block time, or the socket read times out first
        # and every idle poll raises TimeoutError out of the run loop.
        socket_timeout=BLOCK_TIMEOUT_S + 5,
    )
    tool_database_url = os.environ.get("CITYDB_TOOL_DATABASE_URL")
    if not tool_database_url:
        raise RuntimeError("CITYDB_TOOL_DATABASE_URL must be set to run import jobs")
    repository = JobRepository(engine)
    worker = SerialWorker(
        RedisJobQueue(redis), repository, build_handlers(engine, tool_database_url)
    )
    task = asyncio.current_task()
    if task is None:
        raise RuntimeError("Worker requires an asyncio task")
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGTERM, request_stop, stop, task)
    try:
        await serve(
            worker,
            repository,
            redis,
            stop=stop,
            worker_id=f"{socket.gethostname()}-{os.getpid()}",
        )
    finally:
        loop.remove_signal_handler(signal.SIGTERM)
        await redis.aclose()
        engine.dispose()


def main() -> None:
    asyncio.run(async_main())


if __name__ == "__main__":
    main()
