from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal, cast
from uuid import UUID

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Engine,
    MetaData,
    SmallInteger,
    Table,
    Text,
    Uuid,
    insert,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Connection, RowMapping

JobStatus = Literal[
    "queued",
    "running",
    "failed",
    "cancelled",
    "interrupted",
    "completed",
]

LEGAL_TRANSITIONS: dict[str, frozenset[JobStatus]] = {
    "queued": frozenset({"running", "cancelled"}),
    "running": frozenset({"completed", "failed", "cancelled", "interrupted"}),
}
TERMINAL_STATUSES = frozenset({"completed", "failed", "cancelled", "interrupted"})

_metadata = MetaData(schema="app")
_json = JSON(none_as_null=True).with_variant(
    JSONB(none_as_null=True), "postgresql"
)
_job = Table(
    "job",
    _metadata,
    Column("job_id", Uuid(as_uuid=True), primary_key=True),
    Column("type", Text, nullable=False),
    Column("dataset_id", Uuid(as_uuid=True)),
    Column("status", Text, nullable=False),
    Column("progress", SmallInteger, nullable=False),
    Column("phase", Text, nullable=False),
    Column("message", Text, nullable=False),
    Column("error", _json),
    Column("cancellation_requested", Boolean, nullable=False),
    Column("started_at", DateTime(timezone=True)),
    Column("finished_at", DateTime(timezone=True)),
)
_job_event = Table(
    "job_event",
    _metadata,
    Column("event_id", BigInteger, primary_key=True),
    Column("job_id", Uuid(as_uuid=True), nullable=False),
    Column("kind", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("progress", SmallInteger, nullable=False),
    Column("phase", Text, nullable=False),
    Column("message", Text, nullable=False),
    Column("error", _json),
)
_job_columns = (
    _job.c.job_id,
    _job.c.type,
    _job.c.dataset_id,
    _job.c.status,
    _job.c.progress,
    _job.c.phase,
    _job.c.cancellation_requested,
    _job.c.message,
    _job.c.error,
)


@dataclass(frozen=True, slots=True)
class JobSnapshot:
    job_id: UUID
    type: str
    dataset_id: UUID | None
    status: str
    progress: int
    phase: str
    cancellation_requested: bool


@dataclass(frozen=True, slots=True)
class JobEvent:
    event_id: int
    job_id: UUID
    kind: str
    status: str
    progress: int
    phase: str
    message: str
    error: dict[str, object] | None


def _snapshot(row: RowMapping) -> JobSnapshot:
    return JobSnapshot(
        job_id=row["job_id"],
        type=row["type"],
        dataset_id=row["dataset_id"],
        status=row["status"],
        progress=row["progress"],
        phase=row["phase"],
        cancellation_requested=row["cancellation_requested"],
    )


def _insert_event(connection: Connection, row: RowMapping, kind: str) -> None:
    connection.execute(
        insert(_job_event),
        {
            "job_id": row["job_id"],
            "kind": kind,
            "status": row["status"],
            "progress": row["progress"],
            "phase": row["phase"],
            "message": row["message"],
            "error": row["error"],
        },
    )


class JobRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def claim(self, job_id: UUID) -> JobSnapshot | None:
        with self._engine.begin() as connection:
            row = (
                connection.execute(
                    update(_job)
                    .where(_job.c.job_id == job_id, _job.c.status == "queued")
                    .values(status="running", started_at=datetime.now(UTC))
                    .returning(*_job_columns)
                )
                .mappings()
                .one_or_none()
            )
            if row is None:
                return None
            _insert_event(connection, row, "progress")
            return _snapshot(row)

    def transition(
        self,
        job_id: UUID,
        status: JobStatus,
        progress: int,
        phase: str,
        message: str,
        error: dict[str, object] | None = None,
    ) -> JobSnapshot:
        with self._engine.begin() as connection:
            current = (
                connection.execute(
                    select(*_job_columns)
                    .where(_job.c.job_id == job_id)
                    .with_for_update()
                )
                .mappings()
                .one_or_none()
            )
            if current is None:
                raise LookupError(f"Job {job_id} does not exist")
            current_status = cast(str, current["status"])
            if status not in LEGAL_TRANSITIONS.get(current_status, frozenset()):
                raise ValueError(f"Illegal job transition: {current_status} -> {status}")

            values: dict[str, object] = {
                "status": status,
                "progress": progress,
                "phase": phase,
                "message": message,
                "error": error,
            }
            if status in TERMINAL_STATUSES:
                values["finished_at"] = datetime.now(UTC)
            row = (
                connection.execute(
                    update(_job)
                    .where(
                        _job.c.job_id == job_id,
                        _job.c.status == current_status,
                    )
                    .values(**values)
                    .returning(*_job_columns)
                )
                .mappings()
                .one_or_none()
            )
            if row is None:
                raise RuntimeError(f"Job {job_id} changed while transitioning")
            _insert_event(
                connection,
                row,
                "terminal" if status in TERMINAL_STATUSES else "progress",
            )
            return _snapshot(row)

    def is_cancellation_requested(self, job_id: UUID) -> bool:
        with self._engine.connect() as connection:
            return bool(
                connection.execute(
                    select(_job.c.cancellation_requested).where(
                        _job.c.job_id == job_id
                    )
                ).scalar_one()
            )

    def fail_running(self, job_id: UUID) -> JobSnapshot | None:
        with self._engine.begin() as connection:
            row = (
                connection.execute(
                    update(_job)
                    .where(_job.c.job_id == job_id, _job.c.status == "running")
                    .values(
                        status="failed",
                        message="Pekerjaan gagal diproses.",
                        error={
                            "code": "JOB_HANDLER_FAILED",
                            "retryEligible": True,
                        },
                        finished_at=datetime.now(UTC),
                    )
                    .returning(*_job_columns)
                )
                .mappings()
                .one_or_none()
            )
            if row is None:
                return None
            _insert_event(connection, row, "terminal")
            return _snapshot(row)

    def interrupt_running_jobs(self) -> int:
        message = "Pekerjaan terputus saat worker dimulai ulang."
        error = {"code": "WORKER_INTERRUPTED", "retryEligible": True}
        with self._engine.begin() as connection:
            rows = (
                connection.execute(
                    update(_job)
                    .where(_job.c.status == "running")
                    .values(
                        status="interrupted",
                        message=message,
                        error=error,
                        finished_at=datetime.now(UTC),
                    )
                    .returning(*_job_columns)
                )
                .mappings()
                .all()
            )
            for row in rows:
                _insert_event(connection, row, "terminal")
            return len(rows)

    def interrupt_running_job(self, job_id: UUID) -> JobSnapshot | None:
        with self._engine.begin() as connection:
            row = (
                connection.execute(
                    update(_job)
                    .where(_job.c.job_id == job_id, _job.c.status == "running")
                    .values(
                        status="interrupted",
                        message="Pekerjaan terputus saat worker dihentikan.",
                        error={
                            "code": "WORKER_INTERRUPTED",
                            "retryEligible": True,
                        },
                        finished_at=datetime.now(UTC),
                    )
                    .returning(*_job_columns)
                )
                .mappings()
                .one_or_none()
            )
            if row is None:
                return None
            _insert_event(connection, row, "terminal")
            return _snapshot(row)

    def queued_job_ids(self) -> tuple[UUID, ...]:
        with self._engine.connect() as connection:
            return tuple(
                connection.execute(
                    select(_job.c.job_id)
                    .where(_job.c.status == "queued")
                    .order_by(_job.c.job_id)
                ).scalars()
            )

    def events_after(self, job_id: UUID, event_id: int) -> tuple[JobEvent, ...]:
        with self._engine.connect() as connection:
            rows = (
                connection.execute(
                    select(
                        _job_event.c.event_id,
                        _job_event.c.job_id,
                        _job_event.c.kind,
                        _job_event.c.status,
                        _job_event.c.progress,
                        _job_event.c.phase,
                        _job_event.c.message,
                        _job_event.c.error,
                    )
                    .where(
                        _job_event.c.job_id == job_id,
                        _job_event.c.event_id > event_id,
                    )
                    .order_by(_job_event.c.event_id)
                )
                .mappings()
                .all()
            )
        return tuple(
            JobEvent(
                event_id=row["event_id"],
                job_id=row["job_id"],
                kind=row["kind"],
                status=row["status"],
                progress=row["progress"],
                phase=row["phase"],
                message=row["message"],
                error=row["error"],
            )
            for row in rows
        )
