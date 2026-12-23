import contextlib
import os
import secrets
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
DEFAULT_SEPARATOR_VENV = Path(__file__).resolve().parents[2] / ".venv-separator"

AIProviderMode = Literal["auto", "local", "advanced"]
HardwareProfileName = Literal["low_memory", "balanced", "performance"]
ApprovalMode = Literal["review", "automatic_preview", "analysis_only"]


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
    # Read when SECRET_KEY is not set. Created with a random key if it does not exist.
    secret_key_file: Path | None = None
    access_token_expire_minutes: int = 60
    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:5173"]
    # Renders running at the same time, each on its own worker thread.
    audio_workers: int = Field(default=2, ge=1, le=32)
    # Largest single audio file accepted on import, in megabytes.
    max_upload_mb: int = Field(default=2048, ge=1)
    # The separate Python environment of vocal separation (scripts/setup_vocals.py).
    separator_venv: Path = DEFAULT_SEPARATOR_VENV
    # Where its model is. Defaults to DATA_DIR/models/separation; the desktop app brings it.
    separation_models_dir: Path = Path()
    # Set by the Compose files, so messages can show commands that work with Docker.
    compose_command: str = ""

    # Agent orchestration (app/agents/orchestrator.py). These are startup defaults;
    # mode, approval, hardware profile, cloud escalation, and the local model can also be
    # changed at runtime (PATCH /api/agent/config, saved in DATA_DIR/assistant.json).
    # auto: deterministic tools first, then the local model, escalating to Codex only
    # when allowed. local: Ollama only. advanced: Codex CLI only.
    ai_provider_mode: AIProviderMode = "auto"
    ollama_base_url: str = Field(default="http://127.0.0.1:11434", max_length=300)
    ollama_model: str = Field(default="qwen3:4b", min_length=1, max_length=200)
    # Context window for agent planning; empty uses the hardware profile's value.
    ollama_context_window: int | None = Field(default=None, ge=1024, le=131072)
    # How long Ollama keeps the model loaded after a request ("5m", "30s", "0").
    ollama_keep_alive: str = Field(default="5m", pattern=r"^-?\d+(\.\d+)?(ms|s|m|h)?$")
    codex_cli_enabled: bool = True
    # A name on PATH or an absolute path. Settings → AI assistants can override it.
    codex_cli_path: str = Field(default="codex", min_length=1, max_length=1024)
    agent_hardware_profile: HardwareProfileName = "low_memory"
    agent_approval_mode: ApprovalMode = "automatic_preview"
    # Empty values use the hardware profile's limit.
    max_local_inference_jobs: int | None = Field(default=None, ge=1, le=8)
    max_audio_processing_jobs: int | None = Field(default=None, ge=1, le=16)
    max_agent_refinements: int | None = Field(default=None, ge=0, le=5)
    max_agent_iterations: int = Field(default=8, ge=1, le=50)
    max_agent_tool_calls: int = Field(default=20, ge=1, le=200)
    max_agent_processing_steps: int = Field(default=20, ge=1, le=100)
    max_provider_retries: int = Field(default=1, ge=0, le=5)
    agent_timeout_seconds: int = Field(default=300, ge=10, le=7200)
    # Auto mode may hand complex tasks to Codex (cloud). Off until the user turns it on;
    # Codex also needs the cloud consent given in Settings → AI assistants.
    allow_cloud_escalation: bool = False
    # Mixsmith never uploads audio. The setting exists so that turning it on fails loudly.
    allow_raw_audio_upload: bool = False

    @field_validator("cors_origins", mode="before")
    @classmethod
    def split_cors_origins(cls, value: Any) -> Any:
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @field_validator("data_dir", "separator_venv")
    @classmethod
    def resolve_folder(cls, value: Path) -> Path:
        return value.expanduser().resolve()

    @model_validator(mode="after")
    def default_database_url(self) -> "Settings":
        if not self.database_url:
            self.database_url = f"sqlite:///{self.data_dir / 'mixsmith.db'}"
        return self

    @model_validator(mode="after")
    def default_separation_models_dir(self) -> "Settings":
        if self.separation_models_dir == Path():
            self.separation_models_dir = self.data_dir / "models" / "separation"
        return self

    @model_validator(mode="after")
    def refuse_raw_audio_upload(self) -> "Settings":
        if self.allow_raw_audio_upload:
            raise ValueError(
                "ALLOW_RAW_AUDIO_UPLOAD is not supported: Mixsmith never sends audio to an AI "
                "provider. Remove the setting or set it to false."
            )
        return self

    @model_validator(mode="after")
    def read_secret_key_file(self) -> "Settings":
        if self.secret_key_file is not None and self.secret_key == DEV_SECRET_KEY:
            with contextlib.suppress(FileExistsError):
                self.secret_key_file.parent.mkdir(parents=True, exist_ok=True)
                flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
                with os.fdopen(os.open(self.secret_key_file, flags, 0o600), "w") as file:
                    file.write(secrets.token_urlsafe(48))
            self.secret_key = self.secret_key_file.read_text().strip()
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
