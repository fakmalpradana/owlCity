from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID

from redis import Redis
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
)
from sqlalchemy.dialects.postgresql import JSONB

from app.settings import Settings

JOB_QUEUE_KEY = "owlcity:jobs"
_metadata = MetaData(schema="app")
_json = JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql")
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
    Column("input_metadata", _json, nullable=False),
    Column("output_metadata", _json, nullable=False),
    Column("error", _json),
    Column("cancellation_requested", Boolean, nullable=False),
    Column("retry_of_job_id", Uuid(as_uuid=True)),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("started_at", DateTime(timezone=True)),
    Column("finished_at", DateTime(timezone=True)),
)
_job_event = Table(
    "job_event",
    _metadata,
    Column("event_id", BigInteger, primary_key=True, autoincrement=True),
    Column("job_id", Uuid(as_uuid=True), nullable=False),
    Column("kind", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("progress", SmallInteger, nullable=False),
    Column("phase", Text, nullable=False),
    Column("message", Text, nullable=False),
    Column("error", _json),
    Column("created_at", DateTime(timezone=True), nullable=False),
)


class RedisPublisher(Protocol):
    def rpush(self, key: str, value: str) -> object: ...


def enqueue(job_id: UUID) -> None:
    Redis.from_url(Settings().redis_url).rpush(JOB_QUEUE_KEY, str(job_id))


def persist_and_enqueue_job(
    engine: Engine,
    publisher: RedisPublisher,
    *,
    job_id: UUID,
    job_type: str,
    dataset_id: UUID | None = None,
    input_metadata: dict[str, object] | None = None,
    retry_of_job_id: UUID | None = None,
) -> None:
    created_at = datetime.now(UTC)
    message = "Menunggu untuk diproses."
    with engine.begin() as connection:
        connection.execute(
            insert(_job),
            {
                "job_id": job_id,
                "type": job_type,
                "dataset_id": dataset_id,
                "status": "queued",
                "progress": 0,
                "phase": "queued",
                "message": message,
                "input_metadata": input_metadata or {},
                "output_metadata": {},
                "error": None,
                "cancellation_requested": False,
                "retry_of_job_id": retry_of_job_id,
                "created_at": created_at,
                "started_at": None,
                "finished_at": None,
            },
        )
        connection.execute(
            insert(_job_event),
            {
                "job_id": job_id,
                "kind": "snapshot",
                "status": "queued",
                "progress": 0,
                "phase": "queued",
                "message": message,
                "error": None,
                "created_at": created_at,
            },
        )
    publisher.rpush(JOB_QUEUE_KEY, str(job_id))
