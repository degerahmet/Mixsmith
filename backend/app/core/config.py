from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from app import __version__

APP_NAME = "Mixsmith"
APP_VERSION = __version__

# Only for local development. Production startup fails if this value is still in use.
DEV_SECRET_KEY = "dev-only-secret-key-change-me-before-deploying"

# backend/data: inside the repository, ignored by git, and bind-mounted in Docker.
DEFAULT_DATA_DIR = Path(__file__).resolve().parents[2] / "data"


class Settings(BaseSettings):
    # Values come from environment variables. When you run the backend outside Docker,
    # the repo root .env file is read as well, so one file configures both setups.
    model_config = SettingsConfigDict(
        env_file=("../.env", ".env"), extra="ignore", hide_input_in_errors=True
    )

    environment: Literal["development", "production"] = "development"
    # Everything Mixsmith stores lives here: the SQLite database and project workspaces.
    data_dir: Path = DEFAULT_DATA_DIR
    # Defaults to a SQLite file inside data_dir. Override only if you know you need to.
    database_url: str = ""
    secret_key: str = DEV_SECRET_KEY
    access_token_expire_minutes: int = 60
    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:5173"]
    # Renders running at the same time, each on its own worker thread.
    audio_workers: int = Field(default=2, ge=1, le=32)
    # Largest single audio file accepted on import, in megabytes.
    max_upload_mb: int = Field(default=2048, ge=1)

    @field_validator("cors_origins", mode="before")
    @classmethod
    def split_cors_origins(cls, value: Any) -> Any:
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @field_validator("data_dir")
    @classmethod
    def resolve_data_dir(cls, value: Path) -> Path:
        return value.expanduser().resolve()

    @model_validator(mode="after")
    def default_database_url(self) -> "Settings":
        if not self.database_url:
            self.database_url = f"sqlite:///{self.data_dir / 'mixsmith.db'}"
        return self

    @model_validator(mode="after")
    def require_real_secret_in_production(self) -> "Settings":
        if self.environment == "production" and (
            self.secret_key == DEV_SECRET_KEY or len(self.secret_key) < 32
        ):
            raise ValueError("SECRET_KEY must be set to a random value of at least 32 characters")
        return self

    @property
    def projects_dir(self) -> Path:
        return self.data_dir / "projects"


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
