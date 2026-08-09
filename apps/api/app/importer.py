"""Run a CityGML import for an uploaded file and report progress through app.job.

This runs in the worker process (see worker/handlers.py), not in the API. The
API only stores the upload and writes a queued job row, so restarting it mid
import no longer strands that row at "running", and a 512 MB upload no longer
occupies a web worker for the length of a citydb-tool run.

save_upload still runs in the API, because that is where the bytes arrive.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, BinaryIO
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.engine import Engine

MAX_UPLOAD_BYTES = 512 * 1024 * 1024
CHUNK_BYTES = 1024 * 1024
SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")
SCRIPTS = Path(__file__).resolve().parents[3] / "scripts"
# stderr from a failed script goes into the job row, so it has to stay bounded.
MAX_ERROR_CHARS = 2000


class UploadRejected(Exception):
    """The uploaded file is not something we are willing to write to disk."""


def safe_filename(original: str) -> str:
    """A flat, predictable name: no directories, no traversal, still a .gml."""
    basename = Path(str(original)).name
    if not basename.lower().endswith(".gml"):
        raise UploadRejected("Hanya berkas CityGML (.gml) yang bisa diimpor")
    # Sanitise the stem only; folding the extension in can eat it and turn a
    # valid upload into a rejected one.
    stem = SAFE_NAME.sub("_", basename[: -len(".gml")]).strip("._")
    if not stem:
        raise UploadRejected("Nama berkas tidak sah")
    return f"{stem}.gml"


def save_upload(source: BinaryIO, original_filename: str, storage_root: Path) -> Path:
    """Stream the upload to disk, refusing anything oversized or misnamed."""
    name = safe_filename(original_filename)
    destination = Path(storage_root) / "uploads" / str(uuid4())
    destination.mkdir(parents=True, exist_ok=True)
    path = destination / name
    written = 0
    with path.open("wb") as target:
        while chunk := source.read(CHUNK_BYTES):
            written += len(chunk)
            if written > MAX_UPLOAD_BYTES:
                target.close()
                path.unlink(missing_ok=True)
                raise UploadRejected(
                    f"Berkas melebihi batas {MAX_UPLOAD_BYTES // (1024 * 1024)} MB"
                )
            target.write(chunk)
    if written == 0:
        path.unlink(missing_ok=True)
        raise UploadRejected("Berkas kosong")
    return path


def update(engine: Engine, job_id: UUID, *, status: str, phase: str, progress: int,
           message: str, error: dict[str, Any] | None = None,
           dataset_id: UUID | None = None,
           output: dict[str, Any] | None = None) -> None:
    """Write one job state, mirrored into app.job_event so the history survives."""
    now = datetime.now(UTC)
    finished = now if status in {"completed", "failed"} else None
    with engine.begin() as connection:
        connection.execute(
            text("""UPDATE app.job SET status = :status, phase = :phase, progress = :progress,
                    message = :message, error = CAST(:error AS jsonb),
                    dataset_id = COALESCE(CAST(:dataset_id AS uuid), dataset_id),
                    output_metadata = COALESCE(CAST(:output AS jsonb), output_metadata),
                    started_at = COALESCE(started_at, :started_at),
                    finished_at = COALESCE(:finished_at, finished_at)
                    WHERE job_id = :job_id"""),
            {"job_id": job_id, "status": status, "phase": phase, "progress": progress,
             "message": message,
             "error": json.dumps(error) if error else None,
             "dataset_id": str(dataset_id) if dataset_id else None,
             "output": json.dumps(output) if output else None,
             "started_at": now, "finished_at": finished},
        )
        connection.execute(
            text("""INSERT INTO app.job_event (job_id, kind, status, progress, phase, message,
                    error, created_at)
                    VALUES (:job_id, :kind, :status, :progress, :phase, :message,
                    CAST(:error AS jsonb), :created_at)"""),
            {"job_id": job_id, "kind": "terminal" if finished else "progress",
             "status": status, "progress": progress, "phase": phase, "message": message,
             "error": json.dumps(error) if error else None, "created_at": now},
        )


def run_script(name: str, arguments: list[str], database_url: str) -> subprocess.CompletedProcess:
    environment = dict(os.environ, MIGRATION_DATABASE_URL=database_url)
    return subprocess.run(  # noqa: S603 - fixed script names, arguments never shell-interpreted
        [sys.executable, str(SCRIPTS / name), *arguments],
        capture_output=True, text=True, env=environment, check=False,
    )


def summary_of(completed: subprocess.CompletedProcess) -> dict[str, Any]:
    try:
        return json.loads(completed.stdout)
    except json.JSONDecodeError:
        return {}


def run_import(engine: Engine, job_id: UUID, path: Path, display_name: str,
               database_url: str) -> None:
    """Import into 3DCityDB, then derive heights. Reuses the CLI scripts as they are."""
    try:
        update(engine, job_id, status="running", phase="importing", progress=10,
               message=f"Mengimpor {path.name} ke 3DCityDB lewat citydb-tool.")
        ingest = run_script("ingest_citygml.py",
                            ["--file", str(path), "--display-name", display_name],
                            database_url)
        if ingest.returncode != 0:
            # Re-uploading a file that is already loaded is the most likely
            # mistake, and the raw constraint violation does not say so.
            duplicate = "uq_upload_checksum" in ingest.stderr
            update(engine, job_id, status="failed", phase="importing", progress=10,
                   message="Berkas ini sudah pernah diimpor (isinya identik)."
                           if duplicate else "Impor CityGML gagal.",
                   error={"code": "UPLOAD_DUPLICATE" if duplicate else "INGEST_FAILED",
                          "retryEligible": not duplicate,
                          # A duplicate is fully explained by its code, and the
                          # raw stderr is a Python traceback full of server
                          # paths. Only keep it when it is the only clue.
                          "detail": "" if duplicate
                                    else ingest.stderr[-MAX_ERROR_CHARS:]})
            return

        imported = summary_of(ingest)
        dataset_id = UUID(imported["datasetId"]) if imported.get("datasetId") else None
        update(engine, job_id, status="running", phase="deriving", progress=60,
               message=f"{imported.get('objectCount', 0)} objek terbaca, menurunkan tinggi.",
               dataset_id=dataset_id)

        derive = run_script("derive_building_heights.py",
                            ["--dataset-id", str(dataset_id)],
                            database_url)
        derived = summary_of(derive)
        if derive.returncode != 0:
            # A dataset without derived heights still answers search and detail
            # questions, so this is a warning on a finished job, not a failure.
            update(engine, job_id, status="completed", phase="done", progress=100,
                   message="Dataset terimpor, tetapi tinggi bangunan gagal diturunkan.",
                   dataset_id=dataset_id,
                   output={"import": imported,
                           "heightWarning": derive.stderr[-MAX_ERROR_CHARS:]})
            return

        update(engine, job_id, status="running", phase="processing_visuals", progress=80,
               message=f"{derived.get('buildingsDerived', 0)} bangunan bertinggi, "
                       "membangun 3D Tiles.",
               dataset_id=dataset_id)

        tiles = run_script("build_tiles.py", ["--dataset-id", str(dataset_id)], database_url)
        built = summary_of(tiles)
        if tiles.returncode != 0:
            # Without tiles the viewer falls back to extruded footprints, so the
            # dataset is usable and this is a warning, not a failed import.
            update(engine, job_id, status="completed", phase="done", progress=100,
                   message="Dataset terimpor, tetapi 3D Tiles gagal dibangun. "
                           "Viewer memakai ekstrusi footprint.",
                   dataset_id=dataset_id,
                   output={"import": imported, "heights": derived,
                           "tileWarning": tiles.stderr[-MAX_ERROR_CHARS:]})
            return

        update(engine, job_id, status="completed", phase="done", progress=100,
               message=f"Selesai: {imported.get('objectCount', 0)} objek, "
                       f"{derived.get('buildingsDerived', 0)} bangunan bertinggi, "
                       f"{built.get('tileCount', 0)} tile.",
               dataset_id=dataset_id,
               output={"import": imported, "heights": derived, "tiles": built})
    except Exception as error:  # noqa: BLE001 - a crash here must still close the job
        update(engine, job_id, status="failed", phase="importing", progress=0,
               message="Impor berhenti karena kesalahan tak terduga.",
               error={"code": "IMPORT_CRASHED", "retryEligible": True,
                      "detail": str(error)[:MAX_ERROR_CHARS]})
