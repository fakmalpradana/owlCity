"""The correlation id is only useful if it is written down somewhere.

It has always been minted per request and echoed in X-Correlation-ID, but until
now nothing logged it, so a user quoting the id from a failed request had
nothing to look it up in.
"""

from __future__ import annotations

import json
import logging

from app.logging_setup import ACCESS_LOGGER, JsonFormatter, configure


def test_every_line_is_one_json_object() -> None:
    record = logging.LogRecord(
        name="owlcity.test", level=logging.INFO, pathname=__file__, lineno=1,
        msg="GET %s %s", args=("/api/v1/health", 200), exc_info=None,
    )
    line = JsonFormatter().format(record)
    assert "\n" not in line
    payload = json.loads(line)
    assert payload["level"] == "info"
    assert payload["message"] == "GET /api/v1/health 200"


def test_extra_context_is_flattened_into_the_object() -> None:
    record = logging.LogRecord(
        name=ACCESS_LOGGER, level=logging.INFO, pathname=__file__, lineno=1,
        msg="hit", args=(), exc_info=None,
    )
    record.context = {"correlationId": "abc", "status": 404, "durationMs": 1.5}
    payload = json.loads(JsonFormatter().format(record))
    assert payload["correlationId"] == "abc"
    assert payload["status"] == 404
    assert payload["durationMs"] == 1.5


def test_an_exception_is_serialised_as_a_string_not_a_traceback_object() -> None:
    try:
        raise ValueError("boom")
    except ValueError:
        import sys

        record = logging.LogRecord(
            name="owlcity.test", level=logging.ERROR, pathname=__file__, lineno=1,
            msg="failed", args=(), exc_info=sys.exc_info(),
        )
    payload = json.loads(JsonFormatter().format(record))
    assert "ValueError: boom" in payload["exception"]


def test_configure_leaves_exactly_one_handler_when_called_twice() -> None:
    """Reloads and repeated create_app calls must not double every line."""
    configure("INFO")
    configure("DEBUG")
    root = logging.getLogger()
    assert len(root.handlers) == 1
    assert root.level == logging.DEBUG
    configure("INFO")


def test_the_logged_id_is_the_one_in_the_response_header(
    tmp_path, monkeypatch, capsys,
) -> None:
    """The whole point: quote the header, find the line.

    Read from stdout rather than caplog, because configure() replaces the root
    handlers that caplog installs — and stdout is what actually ships.
    """
    for name, value in {
        "STORAGE_ROOT": str(tmp_path),
        "REDIS_URL": "redis://127.0.0.1:6379/0",
        "DATABASE_URL": "postgresql+psycopg://owlcity_api:x@127.0.0.1:5432/citydb",
        "READER_DATABASE_URL": "postgresql+psycopg://owlcity_reader:x@127.0.0.1:5432/citydb",
        "ALLOWED_ORIGINS": "http://127.0.0.1:8000",
        "OLLAMA_BASE_URL": "http://127.0.0.1:11434",
        "OLLAMA_MODEL": "qwen2.5:7b",
        "WORKER_HEARTBEAT_TTL_S": "30",
    }.items():
        monkeypatch.setenv(name, value)

    from app.main import create_app
    from app.settings import Settings
    from fastapi.testclient import TestClient

    application = create_app(Settings())

    @application.get("/probe")
    def probe() -> dict[str, bool]:
        return {"ok": True}

    with TestClient(application) as client:
        response = client.get("/probe?datasetId=abc")

    assert response.status_code == 200
    header_id = response.headers["X-Correlation-ID"]

    lines = [
        json.loads(line)
        for line in capsys.readouterr().out.splitlines()
        if line.startswith("{")
    ]
    access = [line for line in lines
              if line.get("logger") == ACCESS_LOGGER and line.get("path") == "/probe"]
    assert len(access) == 1
    assert access[0]["correlationId"] == header_id
    assert access[0]["status"] == 200
    assert access[0]["method"] == "GET"
    assert access[0]["query"] == "datasetId=abc"
    assert isinstance(access[0]["durationMs"], float)


def test_a_password_in_the_query_string_is_never_logged(tmp_path, monkeypatch) -> None:
    from app.logging_setup import safe_query
    from fastapi import Request

    scope = {
        "type": "http", "method": "GET", "path": "/x",
        "query_string": b"password=hunter2&datasetId=abc&api_key=sk-live",
        "headers": [],
    }
    rendered = safe_query(Request(scope))
    assert "hunter2" not in rendered
    assert "sk-live" not in rendered
    assert "datasetId=abc" in rendered
