"""Machine-wide assistant settings, stored in ``DATA_DIR/assistant.json``.

Projects choose which provider and model to use (``ProjectSettings.ai_provider``); this
file holds how to reach each provider and the limits that apply to every project. It is
a plain JSON file so it needs no migration and survives a database reset.
"""

import ipaddress
import json
import os
import tempfile
import threading
from datetime import datetime
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.core.config import AIProviderMode, ApprovalMode, HardwareProfileName, settings

CONFIG_FILE = "assistant.json"

# Ollama must run on this machine: tool results describe the user's audio. These names
# are this machine (host.docker.internal is the host, seen from the backend container).
LOCAL_HOSTNAMES = {"localhost", "host.docker.internal"}


def is_local_host(host: str) -> bool:
    if host.lower() in LOCAL_HOSTNAMES:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _default_codex() -> str | None:
    path = Path(settings.codex_cli_path).expanduser()
    return str(path) if path.is_absolute() else None


class CodexConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    # Absolute path to the codex executable. Empty: CODEX_CLI_PATH if it is absolute,
    # otherwise search PATH and the usual places.
    executable: str | None = Field(default_factory=lambda: _default_codex(), max_length=1024)
    # A model from `codex debug models`. Empty: Codex's own default for the account.
    model: str | None = Field(default=None, max_length=200)
    # Codex sends prompts and tool results (measurements, track names, settings) to
    # OpenAI. It stays off until the user agrees in Settings.
    cloud_consent: bool = False
    consented_at: datetime | None = None
    turn_timeout_seconds: int = Field(default=600, ge=30, le=3600)

    @field_validator("executable")
    @classmethod
    def absolute_executable(cls, value: str | None) -> str | None:
        if not value:
            return None
        if not Path(value).expanduser().is_absolute():
            raise ValueError("Give the absolute path to the codex executable")
        return str(Path(value).expanduser())


class OllamaConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    base_url: str = Field(default_factory=lambda: settings.ollama_base_url, max_length=300)
    # Used when a project has not picked an Ollama model of its own.
    model: str | None = Field(default=None, max_length=200)
    # Context window to request (num_ctx). Capped to what the model supports.
    context_tokens: int = Field(default=8192, ge=2048, le=131072)
    # Model -> tools -> model rounds before the turn stops.
    max_tool_rounds: int = Field(default=6, ge=1, le=20)
    # Tool calls allowed in one turn, across all rounds.
    max_tool_calls: int = Field(default=12, ge=1, le=50)
    # "auto": native tool calling when the model supports it, otherwise a read-only
    # snapshot of the session. "off": never offer tools.
    tool_calling: Literal["auto", "off"] = "auto"
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    request_timeout_seconds: int = Field(default=300, ge=10, le=3600)

    @field_validator("base_url")
    @classmethod
    def local_url(cls, value: str) -> str:
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("Use an http:// URL such as http://127.0.0.1:11434")
        if not is_local_host(parts.hostname):
            raise ValueError(
                "Ollama must run on this machine (localhost, 127.0.0.1, ::1, or "
                "host.docker.internal) so your session data stays local"
            )
        if parts.path not in ("", "/") or parts.query or parts.fragment:
            raise ValueError("Give only the scheme, host, and port")
        return value.rstrip("/")


class AgentConfig(BaseModel):
    """Runtime choices for agent orchestration. ``None`` means "use the startup default"
    from the environment (``AI_PROVIDER_MODE``, ``AGENT_APPROVAL_MODE``, ...), so a
    saved file never freezes an old default."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    mode: AIProviderMode | None = None
    approval_mode: ApprovalMode | None = None
    hardware_profile: HardwareProfileName | None = None
    # Auto mode may escalate complex tasks to Codex (cloud). Codex also needs
    # codex.cloud_consent.
    allow_cloud_escalation: bool | None = None
    # Ollama model for agent planning when the project has none ("qwen3:4b").
    local_model: str | None = Field(default=None, max_length=200)


class AssistantConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    codex: CodexConfig = Field(default_factory=CodexConfig)
    ollama: OllamaConfig = Field(default_factory=OllamaConfig)
    agent: AgentConfig = Field(default_factory=AgentConfig)


class CodexConfigUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    executable: str | None = Field(default=None, max_length=1024)
    model: str | None = Field(default=None, max_length=200)
    cloud_consent: bool | None = None
    turn_timeout_seconds: int | None = Field(default=None, ge=30, le=3600)


class OllamaConfigUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    base_url: str | None = Field(default=None, max_length=300)
    model: str | None = Field(default=None, max_length=200)
    context_tokens: int | None = Field(default=None, ge=2048, le=131072)
    max_tool_rounds: int | None = Field(default=None, ge=1, le=20)
    max_tool_calls: int | None = Field(default=None, ge=1, le=50)
    tool_calling: Literal["auto", "off"] | None = None
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    request_timeout_seconds: int | None = Field(default=None, ge=10, le=3600)


class AgentConfigUpdate(BaseModel):
    """Only the fields sent change; null resets a field to its startup default."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    mode: AIProviderMode | None = None
    approval_mode: ApprovalMode | None = None
    hardware_profile: HardwareProfileName | None = None
    allow_cloud_escalation: bool | None = None
    local_model: str | None = Field(default=None, max_length=200)


class AssistantConfigUpdate(BaseModel):
    """Partial update. In each section, only the fields sent change; for ``executable``
    and ``model``, null or "" clears the value. In ``agent``, null resets a field."""

    model_config = ConfigDict(extra="forbid")

    codex: CodexConfigUpdate | None = None
    ollama: OllamaConfigUpdate | None = None
    agent: AgentConfigUpdate | None = None


CLEARABLE = {"executable", "model"}

_lock = threading.Lock()


def config_path() -> Path:
    return settings.data_dir / CONFIG_FILE


def load_config() -> AssistantConfig:
    path = config_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return AssistantConfig.model_validate(raw)
    except FileNotFoundError:
        return AssistantConfig()
    except (OSError, ValueError, ValidationError):
        # A hand-edited file that no longer validates falls back to the defaults
        # rather than breaking the studio. Saving from Settings rewrites it.
        return AssistantConfig()


def save_config(config: AssistantConfig) -> None:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".assistant-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(config.model_dump_json(indent=2))
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def apply_update(current: AssistantConfig, update: AssistantConfigUpdate) -> AssistantConfig:
    """Merge ``update`` into ``current`` and validate the result."""
    data = current.model_dump()
    for section in ("codex", "ollama"):
        part: BaseModel | None = getattr(update, section)
        if part is None:
            continue
        for key, value in part.model_dump(exclude_unset=True).items():
            if value is None and key not in CLEARABLE:
                continue
            data[section][key] = value or None if key in CLEARABLE else value
    if update.agent is not None:
        for key, value in update.agent.model_dump(exclude_unset=True).items():
            data["agent"][key] = value or None if key == "local_model" else value
    codex = data["codex"]
    if update.codex is not None and update.codex.cloud_consent is not None:
        if update.codex.cloud_consent and not current.codex.cloud_consent:
            codex["consented_at"] = datetime.now().astimezone()
        elif not update.codex.cloud_consent:
            codex["consented_at"] = None
    return AssistantConfig.model_validate(data)


def update_config(update: AssistantConfigUpdate) -> AssistantConfig:
    with _lock:
        merged = apply_update(load_config(), update)
        save_config(merged)
        return merged
