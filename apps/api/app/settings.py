from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration; migrations receive their URL outside the API process."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    storage_root: Path = Path("storage")
    database_url: str = "postgresql+psycopg://owlcity_api:owlcity-api-dev@db:5432/citydb"
    migration_database_url: str = ""
    redis_url: str = "redis://redis:6379/0"
    allowed_origins: tuple[str, ...] = ("http://localhost:3000", "http://127.0.0.1:3000")
    ollama_base_url: str = "http://host.docker.internal:11434"
    ollama_model: str = "qwen2.5:3b"
    worker_heartbeat_ttl_s: int = 30
