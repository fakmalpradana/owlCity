from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    storage_root: Path
    database_url: str
    migration_database_url: str | None = None
    redis_url: str
    allowed_origins: Annotated[tuple[str, ...], NoDecode]
    ollama_base_url: str
    ollama_model: str
    worker_heartbeat_ttl_s: int = Field(gt=0)

    @field_validator("storage_root", mode="before")
    @classmethod
    def storage_root_is_not_empty(cls, value: object) -> object:
        if not value or not str(value).strip():
            raise ValueError("STORAGE_ROOT must not be empty")
        return value

    @field_validator("database_url")
    @classmethod
    def database_url_uses_app_role(cls, value: str) -> str:
        parsed = urlsplit(value)
        if parsed.scheme not in {"postgresql", "postgresql+psycopg"} or not parsed.hostname:
            raise ValueError("DATABASE_URL must be a PostgreSQL URL")
        if parsed.username != "owlcity_api":
            raise ValueError("DATABASE_URL must use owlcity_api")
        return value

    @field_validator("migration_database_url")
    @classmethod
    def migration_url_uses_migration_authority(cls, value: str | None) -> str | None:
        if value is None:
            return value
        parsed = urlsplit(value)
        if parsed.scheme not in {"postgresql", "postgresql+psycopg"} or not parsed.hostname:
            raise ValueError("MIGRATION_DATABASE_URL must be a PostgreSQL URL")
        if parsed.username != "postgres":
            raise ValueError("MIGRATION_DATABASE_URL must use postgres")
        return value

    @field_validator("redis_url")
    @classmethod
    def redis_url_has_supported_scheme(cls, value: str) -> str:
        parsed = urlsplit(value)
        if parsed.scheme not in {"redis", "rediss"} or not parsed.hostname:
            raise ValueError("REDIS_URL must be a Redis URL")
        return value

    @field_validator("allowed_origins", mode="before")
    @classmethod
    def split_allowed_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return tuple(origin.strip() for origin in value.split(",") if origin.strip())
        return value

    @field_validator("allowed_origins")
    @classmethod
    def allowed_origins_are_local(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if not value:
            raise ValueError("ALLOWED_ORIGINS must not be empty")
        for origin in value:
            parsed = urlsplit(origin)
            if (
                origin == "*"
                or parsed.scheme not in {"http", "https"}
                or parsed.hostname not in {"localhost", "127.0.0.1"}
                or parsed.path not in {"", "/"}
                or parsed.query
                or parsed.fragment
            ):
                raise ValueError("ALLOWED_ORIGINS must contain only local HTTP origins")
        return value

    @field_validator("ollama_base_url")
    @classmethod
    def ollama_url_has_http_scheme(cls, value: str) -> str:
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("OLLAMA_BASE_URL must be an HTTP URL")
        return value

    @field_validator("ollama_model")
    @classmethod
    def ollama_model_is_not_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("OLLAMA_MODEL must not be empty")
        return value

    @model_validator(mode="after")
    def migration_url_is_distinct(self) -> "Settings":
        if self.migration_database_url is None:
            return self
        database = urlsplit(self.database_url)
        migration = urlsplit(self.migration_database_url)
        if (
            self.migration_database_url == self.database_url
            or (migration.hostname, migration.port, migration.path)
            != (database.hostname, database.port, database.path)
        ):
            raise ValueError("MIGRATION_DATABASE_URL must differ from DATABASE_URL")
        return self

    def require_migration_database_url(self) -> str:
        if self.migration_database_url is None:
            raise ValueError("MIGRATION_DATABASE_URL must be supplied explicitly")
        return self.migration_database_url
