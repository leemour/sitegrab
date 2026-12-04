import os
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


# One folder outside git holds a user's private site files and everything they produced, so a run can be
# reproduced or moved to another machine by copying that folder.
def sitegrab_home() -> Path:
    return Path(os.environ.get("SITEGRAB_HOME") or Path.home() / ".sitegrab").expanduser()


def data_home() -> Path:
    return sitegrab_home() / "data"


def sites_home() -> Path:
    return sitegrab_home() / "sites"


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
