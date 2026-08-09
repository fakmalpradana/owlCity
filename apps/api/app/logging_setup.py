"""One JSON line per request, carrying the correlation id that already existed.

The middleware in main.py has been minting an X-Correlation-ID per request and
echoing it in the response header since the beginning, but nothing ever wrote it
down. So a user could quote the id from a failed request and there was nothing
to look it up in.

ponytail: stdlib logging with a small Formatter, no structlog and no
python-json-logger. The whole contract is "one JSON object per line", which
json.dumps already is.
"""

from __future__ import annotations

import json
import logging
import sys
import time
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import Request, Response

ACCESS_LOGGER = "owlcity.access"

# Anything here would be a credential or a password in a log file.
REDACTED_QUERY_KEYS = {"password", "token", "secret", "key", "api_key"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "message": record.getMessage(),
        }
        # Anything the caller attached with extra={...}: correlationId, path,
        # status, and so on.
        for key, value in getattr(record, "context", {}).items():
            payload[key] = value
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure(level: str = "INFO") -> None:
    """Point the root logger at stdout as JSON. Safe to call more than once."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    for existing in list(root.handlers):
        root.removeHandler(existing)
    root.addHandler(handler)
    root.setLevel(level.upper())
    # uvicorn keeps its own handlers, which would print the same line twice in
    # a different format.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True


def safe_query(request: Request) -> str:
    parts = []
    for key, value in request.query_params.multi_items():
        hide = key.lower() in REDACTED_QUERY_KEYS
        parts.append(f"{key}={'[redacted]' if hide else value}")
    return "&".join(parts)


async def log_request(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Log one line after the response, with the id the correlation middleware set."""
    logger = logging.getLogger(ACCESS_LOGGER)
    started = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        logger.info(
            "%s %s %s",
            request.method,
            request.url.path,
            status,
            extra={"context": {
                "correlationId": getattr(request.state, "correlation_id", None),
                "method": request.method,
                "path": request.url.path,
                "query": safe_query(request),
                "status": status,
                "durationMs": round((time.perf_counter() - started) * 1000, 1),
                # The account, not the IP: behind a reverse proxy every request
                # comes from the same address.
                "client": request.client.host if request.client else None,
            }},
        )
