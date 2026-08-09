from time import monotonic
from typing import Protocol
from uuid import UUID

JOB_QUEUE_KEY = "owlcity:jobs"
# How long one BLPOP waits. The Redis client's socket_timeout must be larger
# than this, or the socket read times out before the blocking command returns
# and every idle poll raises. See worker/main.py.
BLOCK_TIMEOUT_S = 5


class BlockingRedisList(Protocol):
    async def blpop(
        self, key: str, timeout: float
    ) -> tuple[bytes | str, bytes | str] | None: ...


class RedisJobQueue:
    def __init__(self, redis: BlockingRedisList) -> None:
        self._redis = redis

    async def dequeue(self, timeout_s: int = BLOCK_TIMEOUT_S) -> UUID | None:
        deadline = monotonic() + timeout_s
        remaining = float(timeout_s)
        while remaining > 0:
            item = await self._redis.blpop(JOB_QUEUE_KEY, timeout=remaining)
            if item is None:
                return None
            payload = item[1]
            try:
                return UUID(
                    payload.decode() if isinstance(payload, bytes) else payload
                )
            except (UnicodeDecodeError, ValueError):
                remaining = deadline - monotonic()
        return None
