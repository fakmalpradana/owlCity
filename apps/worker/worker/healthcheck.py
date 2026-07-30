import json
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal, Protocol

from redis import Redis
from redis.exceptions import RedisError

HEARTBEAT_KEY = "owlcity:worker:heartbeat"
HEARTBEAT_TTL_S = 30
_FIELDS = {"workerId", "concurrency", "lastSeen"}
_RFC3339 = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$"
)


class HeartbeatRedis(Protocol):
    def set(self, key: str, value: str, *, ex: int) -> object: ...

    def get(self, key: str) -> bytes | str | None: ...

    def ttl(self, key: str) -> int: ...


@dataclass(frozen=True, slots=True)
class HeartbeatResult:
    status: Literal["ok", "unavailable"]


def heartbeat_payload(worker_id: str, concurrency: int, now: datetime) -> str:
    if not worker_id.strip() or type(concurrency) is not int:
        raise ValueError("Invalid worker heartbeat identity")
    if now.utcoffset() is None:
        raise ValueError("Heartbeat time must include a UTC offset")
    return json.dumps(
        {
            "workerId": worker_id,
            "concurrency": concurrency,
            "lastSeen": now.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        },
        separators=(",", ":"),
    )


def write_heartbeat(
    redis: HeartbeatRedis,
    worker_id: str,
    *,
    concurrency: int,
    now: datetime,
) -> None:
    redis.set(
        HEARTBEAT_KEY,
        heartbeat_payload(worker_id, concurrency, now),
        ex=HEARTBEAT_TTL_S,
    )


def check_heartbeat(
    redis: HeartbeatRedis,
    *,
    now: datetime,
) -> HeartbeatResult:
    try:
        if now.utcoffset() is None:
            return HeartbeatResult("unavailable")
        raw = redis.get(HEARTBEAT_KEY)
        ttl = redis.ttl(HEARTBEAT_KEY)
        payload = json.loads(raw) if raw is not None else None
        if (
            not isinstance(payload, dict)
            or set(payload) != _FIELDS
            or not isinstance(payload["workerId"], str)
            or not payload["workerId"].strip()
            or type(payload["concurrency"]) is not int
            or payload["concurrency"] != 1
            or not isinstance(payload["lastSeen"], str)
            or not _RFC3339.fullmatch(payload["lastSeen"])
            or type(ttl) is not int
            or not 0 <= ttl <= HEARTBEAT_TTL_S
        ):
            return HeartbeatResult("unavailable")
        last_seen = datetime.fromisoformat(payload["lastSeen"].replace("Z", "+00:00"))
        age = (now.astimezone(UTC) - last_seen.astimezone(UTC)).total_seconds()
        if not 0 <= age <= HEARTBEAT_TTL_S:
            return HeartbeatResult("unavailable")
    except (
        ConnectionError,
        RedisError,
        TimeoutError,
        TypeError,
        ValueError,
        UnicodeDecodeError,
        OverflowError,
    ):
        return HeartbeatResult("unavailable")
    return HeartbeatResult("ok")


def main() -> int:
    redis_url = os.environ.get("REDIS_URL")
    if not redis_url:
        return 1
    redis = Redis.from_url(
        redis_url,
        socket_connect_timeout=3,
        socket_timeout=3,
    )
    try:
        result = check_heartbeat(redis, now=datetime.now(UTC))
    finally:
        redis.close()
    return 0 if result.status == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
