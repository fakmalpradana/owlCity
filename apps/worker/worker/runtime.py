import asyncio
from collections.abc import Awaitable, Callable, Mapping
from uuid import UUID

from worker.job_repository import JobRepository, JobSnapshot
from worker.queue import RedisJobQueue

JobHandler = Callable[[JobSnapshot, JobRepository], Awaitable[None]]


class SerialWorker:
    def __init__(
        self,
        queue: RedisJobQueue,
        repository: JobRepository,
        handlers: Mapping[str, JobHandler],
    ) -> None:
        self._queue = queue
        self._repository = repository
        self._handlers = handlers
        self._run_lock = asyncio.Lock()
        self.last_claimed_job_id: UUID | None = None

    async def run_once(self) -> bool:
        async with self._run_lock:
            return await self._run_once()

    async def _run_once(self) -> bool:
        job_id = await self._queue.dequeue()
        if job_id is None:
            return False
        snapshot = self._repository.claim(job_id)
        if snapshot is None:
            return True
        self.last_claimed_job_id = snapshot.job_id
        if (
            snapshot.cancellation_requested
            or self._repository.is_cancellation_requested(snapshot.job_id)
        ):
            self._repository.transition(
                snapshot.job_id,
                "cancelled",
                snapshot.progress,
                "cancelled",
                "Pekerjaan dibatalkan.",
                {"code": "JOB_CANCELLED", "retryEligible": True},
            )
            return True
        handler = self._handlers.get(snapshot.type)
        if handler is None:
            self._repository.transition(
                snapshot.job_id,
                "failed",
                snapshot.progress,
                snapshot.phase,
                "Jenis pekerjaan tidak didukung.",
                {"code": "JOB_HANDLER_MISSING", "retryEligible": False},
            )
            return True
        try:
            await handler(snapshot, self._repository)
        except asyncio.CancelledError:
            raise
        except Exception:
            self._repository.fail_running(snapshot.job_id)
        return True
