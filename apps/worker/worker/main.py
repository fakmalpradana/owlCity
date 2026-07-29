import asyncio
import os
import signal
import socket
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime
from typing import Protocol

from redis.asyncio import Redis
from sqlalchemy import create_engine

from worker.healthcheck import HEARTBEAT_KEY, HEARTBEAT_TTL_S, heartbeat_payload
from worker.job_repository import JobRepository
from worker.queue import JOB_QUEUE_KEY, RedisJobQueue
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
        await redis.set(
            HEARTBEAT_KEY,
            heartbeat_payload(worker_id, 1, now()),
            ex=HEARTBEAT_TTL_S,
        )
        await asyncio.sleep(HEARTBEAT_INTERVAL_S)


async def serve(
    worker: SerialWorker,
    repository: JobRepository,
    redis: AsyncRedis,
    *,
    worker_id: str,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> None:
    repository.interrupt_running_jobs()
    for job_id in repository.queued_job_ids():
        await redis.rpush(JOB_QUEUE_KEY, str(job_id))

    heartbeat = asyncio.create_task(heartbeat_loop(redis, worker_id, now))
    try:
        while True:
            await worker.run_once()
    except asyncio.CancelledError:
        with suppress(Exception):
            repository.interrupt_running_jobs()
        raise
    finally:
        heartbeat.cancel()
        with suppress(asyncio.CancelledError, Exception):
            await heartbeat


async def async_main() -> None:
    if os.environ.get("WORKER_CONCURRENCY") != "1":
        raise RuntimeError("WORKER_CONCURRENCY must be exactly 1")

    engine = create_engine(os.environ["DATABASE_URL"], pool_pre_ping=True)
    redis = Redis.from_url(
        os.environ["REDIS_URL"],
        socket_connect_timeout=3,
        socket_timeout=3,
    )
    repository = JobRepository(engine)
    worker = SerialWorker(RedisJobQueue(redis), repository, {})
    task = asyncio.current_task()
    if task is None:
        raise RuntimeError("Worker requires an asyncio task")
    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGTERM, task.cancel)
    try:
        await serve(
            worker,
            repository,
            redis,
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
