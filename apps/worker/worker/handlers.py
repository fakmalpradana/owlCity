"""What the worker actually does with a job it has claimed.

The worker had a queue, a repository, a heartbeat, and a claim protocol, but
`SerialWorker(..., {})` — an empty handler map. Every import therefore ran
inside the API process through BackgroundTasks, which meant a restart during an
import left an app.job row stuck at "running" forever, and a 512 MB upload held
a web worker for the whole citydb-tool run.

The import logic itself is not duplicated here: it is app.importer.run_import,
the same function the API used to call.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Engine

from worker.job_repository import JobRepository, JobSnapshot


def read_input_metadata(engine: Engine, job_id: Any) -> dict[str, Any]:
    with engine.connect() as connection:
        row = connection.execute(
            text("SELECT input_metadata FROM app.job WHERE job_id = :job_id"),
            {"job_id": job_id},
        ).scalar_one_or_none()
    return dict(row or {})


def make_import_handler(engine: Engine, database_url: str):
    """Run one CityGML import to completion, off the event loop.

    run_import is blocking (it shells out to citydb-tool, then to pg2b3dm) and
    writes its own progress and terminal state into app.job, so there is nothing
    for the caller to transition afterwards.
    """
    from app import importer  # noqa: PLC0415 - apps/api is only on the worker path at runtime

    async def handle(snapshot: JobSnapshot, repository: JobRepository) -> None:
        metadata = read_input_metadata(engine, snapshot.job_id)
        storage_path = metadata.get("storagePath")
        if not storage_path or not Path(storage_path).is_file():
            importer.update(
                engine, snapshot.job_id, status="failed", phase="importing", progress=0,
                message="Berkas unggahan tidak ditemukan lagi di storage.",
                error={"code": "UPLOAD_MISSING", "retryEligible": False,
                       "detail": str(storage_path)},
            )
            return
        await asyncio.to_thread(
            importer.run_import,
            engine,
            snapshot.job_id,
            Path(storage_path),
            metadata.get("displayName") or Path(storage_path).stem,
            database_url,
        )

    return handle


def build_handlers(engine: Engine, database_url: str) -> dict[str, Any]:
    return {"import": make_import_handler(engine, database_url)}
