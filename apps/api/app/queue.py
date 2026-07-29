from uuid import UUID

from redis import Redis

from app.settings import Settings

JOB_QUEUE_KEY = "owlcity:jobs"


def enqueue(job_id: UUID) -> None:
    Redis.from_url(Settings().redis_url).rpush(JOB_QUEUE_KEY, str(job_id))
