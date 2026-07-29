from typing import Protocol
from uuid import UUID

JOB_QUEUE_KEY = "owlcity:jobs"


class BlockingRedisList(Protocol):
    async def blpop(
        self, key: str, timeout: int
    ) -> tuple[bytes | str, bytes | str] | None: ...


class RedisJobQueue:
    def __init__(self, redis: BlockingRedisList) -> None:
        self._redis = redis

    async def dequeue(self, timeout_s: int = 5) -> UUID | None:
        item = await self._redis.blpop(JOB_QUEUE_KEY, timeout=timeout_s)
        if item is None:
            return None
        payload = item[1]
        return UUID(payload.decode() if isinstance(payload, bytes) else payload)
