from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from sqlalchemy.engine import URL, make_url


def postgres_url(value: str, name: str) -> URL:
    try:
        parsed = make_url(value)
        port = parsed.port
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a PostgreSQL URL") from None
    if (
        parsed.drivername not in {"postgresql", "postgresql+psycopg"}
        or not parsed.host
        or port is None
        or not parsed.database
        or parsed.database == "postgres"
        or parsed.query
    ):
        raise ValueError(f"{name} must be a PostgreSQL URL without query parameters")
    return parsed


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    storage_root: Path
    database_url: str
    reader_database_url: str
    migration_database_url: str | None = None
    # The URL handed to the CLI scripts. Deliberately not the migration URL:
    # that one is the postgres superuser, and the API must never hold it.
    tool_database_url: str | None = None
    redis_url: str
    allowed_origins: Annotated[tuple[str, ...], NoDecode]
    ollama_base_url: str
    ollama_model: str
    # Keeps the model and its prefix KV cache resident between questions.
    ollama_keep_alive: str = "30m"
    worker_heartbeat_ttl_s: int
    session_secret: str = ""
    log_level: str = "INFO"
    llm_default_provider: str = "ollama"
    gemini_enabled: bool = False
    gemini_model: str = ""
    gemini_api_key: str = ""

    @field_validator("session_secret")
    @classmethod
    def session_secret_is_absent_or_strong(cls, value: str) -> str:
        """Empty is allowed so tests and the CLI can construct Settings.

        A short secret is not: the whole session scheme rests on it, and a
        guessable one lets anyone mint an admin cookie. Auth routes return 503
        rather than run without it.
        """
        if value and len(value) < 32:
            raise ValueError("SESSION_SECRET must be at least 32 characters")
        return value

    @field_validator("log_level")
    @classmethod
    def log_level_is_known(cls, value: str) -> str:
        level = value.upper()
        if level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError("LOG_LEVEL must be a standard logging level name")
        return level

    @field_validator("llm_default_provider")
    @classmethod
    def default_provider_is_known(cls, value: str) -> str:
        if value not in {"ollama", "gemini"}:
            raise ValueError("LLM_DEFAULT_PROVIDER must be 'ollama' or 'gemini'")
        return value

    @field_validator("storage_root", mode="before")
    @classmethod
    def storage_root_is_not_empty(cls, value: object) -> object:
        if not value or not str(value).strip():
            raise ValueError("STORAGE_ROOT must not be empty")
        return value

    @field_validator("database_url")
    @classmethod
    def database_url_uses_app_role(cls, value: str) -> str:
        if postgres_url(value, "DATABASE_URL").username != "owlcity_api":
            raise ValueError("DATABASE_URL must use owlcity_api")
        return value

    @field_validator("reader_database_url")
    @classmethod
    def reader_url_uses_reader_role(cls, value: str) -> str:
        if postgres_url(value, "READER_DATABASE_URL").username != "owlcity_reader":
            raise ValueError("READER_DATABASE_URL must use owlcity_reader")
        return value

    @field_validator("migration_database_url")
    @classmethod
    def migration_url_uses_migration_authority(cls, value: str | None) -> str | None:
        if value is None:
            return value
        if postgres_url(value, "MIGRATION_DATABASE_URL").username != "postgres":
            raise ValueError("MIGRATION_DATABASE_URL must use postgres")
        return value

    @field_validator("tool_database_url")
    @classmethod
    def tool_url_uses_tool_role(cls, value: str | None) -> str | None:
        if value is None:
            return value
        if postgres_url(value, "TOOL_DATABASE_URL").username != "owlcity_tool":
            raise ValueError("TOOL_DATABASE_URL must use owlcity_tool")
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
    def allowed_origins_are_explicit(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        """Named origins only, and plain HTTP only on the loopback interface.

        A deployed instance has a real domain, so this cannot be localhost-only.
        What it still refuses is the part that actually matters: a wildcard, and
        an unencrypted origin anywhere a network can see it.
        """
        if not value:
            raise ValueError("ALLOWED_ORIGINS must not be empty")
        for origin in value:
            parsed = urlsplit(origin)
            local = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
            if (
                origin == "*"
                or parsed.scheme not in {"http", "https"}
                or not parsed.hostname
                or parsed.path not in {"", "/"}
                or parsed.query
                or parsed.fragment
            ):
                raise ValueError(
                    "ALLOWED_ORIGINS must contain explicit scheme://host[:port] origins"
                )
            if parsed.scheme == "http" and not local:
                raise ValueError(
                    f"ALLOWED_ORIGINS entry '{origin}' must use https: "
                    "plain HTTP is only allowed on localhost"
                )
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

    @field_validator("worker_heartbeat_ttl_s")
    @classmethod
    def heartbeat_ttl_is_fixed(cls, value: int) -> int:
        if value != 30:
            raise ValueError("WORKER_HEARTBEAT_TTL_S must be exactly 30")
        return value

    @model_validator(mode="after")
    def database_urls_share_authority(self) -> "Settings":
        database = postgres_url(self.database_url, "DATABASE_URL")
        target = (database.host, database.port, database.database)
        reader = postgres_url(self.reader_database_url, "READER_DATABASE_URL")
        if (reader.host, reader.port, reader.database) != target:
            raise ValueError("READER_DATABASE_URL must target the same database as DATABASE_URL")
        if self.migration_database_url is not None:
            migration = postgres_url(self.migration_database_url, "MIGRATION_DATABASE_URL")
            if (
                self.migration_database_url == self.database_url
                or (migration.host, migration.port, migration.database) != target
            ):
                raise ValueError("MIGRATION_DATABASE_URL must differ from DATABASE_URL")
        if self.tool_database_url is not None:
            tool = postgres_url(self.tool_database_url, "TOOL_DATABASE_URL")
            if (tool.host, tool.port, tool.database) != target:
                raise ValueError("TOOL_DATABASE_URL must target the same database as DATABASE_URL")
        return self

    def require_migration_database_url(self) -> str:
        if self.migration_database_url is None:
            raise ValueError("MIGRATION_DATABASE_URL must be supplied explicitly")
        return self.migration_database_url

    def require_tool_database_url(self) -> str:
        if self.tool_database_url is None:
            raise ValueError("TOOL_DATABASE_URL must be supplied explicitly")
        return self.tool_database_url
