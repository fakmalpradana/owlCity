from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.engine import Connection, Engine

from app.settings import Settings

_application_engine: Engine | None = None
_application_settings: Settings | None = None


def create_engine_from_settings(settings: Settings) -> Engine:
    return create_engine(settings.database_url, pool_pre_ping=True)


def configure_application_engine(settings: Settings) -> None:
    global _application_engine, _application_settings
    _application_engine = None
    _application_settings = settings


def get_connection() -> Iterator[Connection]:
    global _application_engine
    if _application_settings is None:
        raise RuntimeError("Application database engine is not configured")
    if _application_engine is None:
        _application_engine = create_engine_from_settings(_application_settings)
    with _application_engine.connect() as connection:
        yield connection
