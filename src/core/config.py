import os
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def data_home() -> Path:
    if explicit := os.environ.get("SITEGRAB_DATA_DIR"):
        return Path(explicit).expanduser()
    base = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
    return Path(base) / "sitegrab"


def config_home() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "sitegrab"


def default_database_url() -> str:
    return f"sqlite+aiosqlite:///{data_home() / 'sitegrab.db'}"


class Settings(BaseSettings):
    # The installed CLI runs from any folder, so a stray .env or DATABASE_URL there must not reach it.
    model_config = SettingsConfigDict(env_prefix="SITEGRAB_", extra="ignore")

    app_name: str = "sitegrab"
    environment: str = Field(default="dev", description="dev|staging|prod")

    api_key: str = Field(default="change-me")

    database_url: str = Field(
        default_factory=default_database_url,
        description="SQLite in the data home by default; a postgresql+asyncpg:// URL also works",
    )


settings = Settings()
