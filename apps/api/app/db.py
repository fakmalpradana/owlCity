from collections.abc import Iterator

from fastapi import Request
from sqlalchemy import create_engine
from sqlalchemy.engine import Connection, Engine

from app.settings import Settings


def create_engine_from_settings(settings: Settings) -> Engine:
    return create_engine(
        settings.database_url,
        pool_pre_ping=True,
        connect_args={
            "connect_timeout": 1,
            "options": "-c statement_timeout=750",
        },
    )


def get_connection(request: Request) -> Iterator[Connection]:
    with request.app.state.db_engine.connect() as connection:
        yield connection
