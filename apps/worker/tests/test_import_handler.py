"""The worker used to be started with an empty handler map, so it did nothing.

These tests pin the two things that matter about the handler: it is actually
registered under the job type the API enqueues, and a job whose uploaded file
has gone missing fails cleanly instead of raising out of the runtime.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from worker import handlers

JOB_ID = uuid4()


class FakeEngine:
    """Stands in for a SQLAlchemy Engine; only read_input_metadata touches it."""

    def __init__(self, metadata: dict) -> None:
        self.metadata = metadata

    def connect(self):  # noqa: ANN201 - context manager stub
        engine = self

        class Connection:
            def __enter__(self):  # noqa: ANN204
                return self

            def __exit__(self, *_: object) -> bool:
                return False

            def execute(self, *_: object, **__: object):  # noqa: ANN202
                return SimpleNamespace(scalar_one_or_none=lambda: engine.metadata)

        return Connection()


def snapshot() -> SimpleNamespace:
    return SimpleNamespace(job_id=JOB_ID, type="import")


def test_the_socket_timeout_outlives_a_blocking_dequeue() -> None:
    """The worker died on its first idle poll until this held.

    BLPOP blocks for BLOCK_TIMEOUT_S. If the client's socket_timeout is shorter,
    the socket read raises before the command returns, so an idle queue — the
    normal state — kills the process rather than simply returning None.
    """
    import inspect

    from worker import main
    from worker.queue import BLOCK_TIMEOUT_S, RedisJobQueue

    assert inspect.signature(RedisJobQueue.dequeue).parameters[
        "timeout_s"
    ].default == BLOCK_TIMEOUT_S

    source = inspect.getsource(main.async_main)
    assert "socket_timeout=BLOCK_TIMEOUT_S + 5" in source, (
        "socket_timeout must be derived from BLOCK_TIMEOUT_S, not hardcoded shorter"
    )


def test_the_import_type_is_registered() -> None:
    """SerialWorker looks handlers up by snapshot.type; "import" must be there."""
    registered = handlers.build_handlers(FakeEngine({}), "postgresql+psycopg://x")
    assert set(registered) == {"import"}


def test_a_vanished_upload_fails_the_job_instead_of_raising(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    recorded: dict = {}

    def record_update(_engine, job_id, **fields) -> None:
        recorded.update(fields, job_id=job_id)

    def must_not_run(*_args, **_kwargs) -> None:
        raise AssertionError("run_import must not start without the source file")

    from app import importer

    monkeypatch.setattr(importer, "update", record_update)
    monkeypatch.setattr(importer, "run_import", must_not_run)

    handler = handlers.make_import_handler(
        FakeEngine({"storagePath": str(tmp_path / "gone.gml"), "displayName": "X"}),
        "postgresql+psycopg://x",
    )
    asyncio.run(handler(snapshot(), object()))

    assert recorded["status"] == "failed"
    assert recorded["error"]["code"] == "UPLOAD_MISSING"
    assert recorded["error"]["retryEligible"] is False


def test_a_present_upload_is_handed_to_run_import(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = tmp_path / "city.gml"
    source.write_text("<CityModel/>", encoding="utf-8")
    calls: list[tuple] = []

    from app import importer

    monkeypatch.setattr(
        importer, "run_import",
        lambda engine, job_id, path, name, url: calls.append((job_id, path, name, url)),
    )

    handler = handlers.make_import_handler(
        FakeEngine({"storagePath": str(source), "displayName": "Pogung"}),
        "postgresql+psycopg://tool",
    )
    asyncio.run(handler(snapshot(), object()))

    assert calls == [(JOB_ID, source, "Pogung", "postgresql+psycopg://tool")]


def test_a_missing_display_name_falls_back_to_the_filename(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = tmp_path / "pogung-batch2.gml"
    source.write_text("<CityModel/>", encoding="utf-8")
    names: list[str] = []

    from app import importer

    monkeypatch.setattr(
        importer, "run_import",
        lambda _e, _j, _p, name, _u: names.append(name),
    )

    handler = handlers.make_import_handler(
        FakeEngine({"storagePath": str(source)}), "postgresql+psycopg://tool"
    )
    asyncio.run(handler(snapshot(), object()))

    assert names == ["pogung-batch2"]
