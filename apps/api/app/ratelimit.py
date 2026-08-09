"""A fixed-window counter in Redis, for the two routes that cost real resources.

One Copilot turn runs local LLM inference for tens of seconds, and one import
runs citydb-tool over a file that may be half a gigabyte. Without a limit a
single logged-in account can keep the server busy indefinitely.

ponytail: fixed window, not a sliding one or a token bucket. A fixed window lets
through up to 2x the limit across a window boundary; for "stop one account from
monopolising the box" that is fine. Swap for a sliding window if the exact rate
ever matters.
"""

from __future__ import annotations

from fastapi import HTTPException, Request
from redis.exceptions import RedisError


def consume(redis: object, bucket: str, identity: str, limit: int, window_s: int) -> int:
    """Count this hit and return how many remain. Negative means over budget."""
    key = f"ratelimit:{bucket}:{identity}"
    used = redis.incr(key)  # type: ignore[attr-defined]
    if used == 1:
        redis.expire(key, window_s)  # type: ignore[attr-defined]
    return limit - int(used)


def enforce(request: Request, bucket: str, identity: str, limit: int, window_s: int) -> None:
    redis = getattr(request.app.state, "redis_client", None)
    if redis is None:
        return
    try:
        remaining = consume(redis, bucket, identity, limit, window_s)
    except RedisError:
        # Redis being down must not take the whole API down with it. Health
        # already reports the outage; failing open here is the lesser harm,
        # because every one of these routes still requires a logged-in account.
        return
    if remaining < 0:
        raise HTTPException(
            status_code=429,
            detail=f"Terlalu banyak permintaan. Coba lagi dalam {window_s} detik.",
            headers={"Retry-After": str(window_s)},
        )
