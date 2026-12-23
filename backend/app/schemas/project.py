from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

NAME_MAX = 200
DESCRIPTION_MAX = 2000

SampleRate = Literal[44100, 48000, 88200, 96000]
BitDepth = Literal[16, 24, 32]
ExportFormat = Literal["wav", "flac"]
AIProvider = Literal["none", "codex", "ollama"]
WorkspaceFolderName = Literal["originals", "references", "previews", "exports", "session"]


class ProjectSettings(BaseModel):
    """Project-level settings. Stored as JSON, so new fields need only a default here."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    sample_rate: SampleRate = 48000
    bit_depth: BitDepth = 24
    # Loudness target for mastering, in integrated LUFS. -14 suits most streaming services.
    target_lufs: float = Field(default=-14.0, ge=-30.0, le=-5.0)
    # Highest true peak the master may reach, in dBTP.
    true_peak_ceiling_db: float = Field(default=-1.0, ge=-6.0, le=0.0)
    export_format: ExportFormat = "wav"
    # Which assistant suggests mix moves. "none" keeps everything manual.
    ai_provider: AIProvider = "none"
    # The Ollama model to use when ai_provider is "ollama", for example "llama3.1:8b".
    ollama_model: str | None = Field(default=None, max_length=200)
    # Picks which genre preferences of the Personal Sound Profile apply.
    genre: str | None = Field(default=None, max_length=50)


class ProjectSettingsUpdate(BaseModel):
    """Partial settings update: only the fields sent are changed."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    sample_rate: SampleRate | None = None
    bit_depth: BitDepth | None = None
    target_lufs: float | None = Field(default=None, ge=-30.0, le=-5.0)
    true_peak_ceiling_db: float | None = Field(default=None, ge=-6.0, le=0.0)
    export_format: ExportFormat | None = None
    ai_provider: AIProvider | None = None
    ollama_model: str | None = Field(default=None, max_length=200)
    genre: str | None = Field(default=None, max_length=50)


class ProjectCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=NAME_MAX)
    description: str | None = Field(default=None, max_length=DESCRIPTION_MAX)
    settings: ProjectSettings = Field(default_factory=ProjectSettings)


class ProjectUpdate(BaseModel):
    """Rename a project or change its description. Settings have their own endpoint."""

    model_config = ConfigDict(str_strip_whitespace=True)

    name: str | None = Field(default=None, min_length=1, max_length=NAME_MAX)
    description: str | None = Field(default=None, max_length=DESCRIPTION_MAX)

    @field_validator("name")
    @classmethod
    def name_not_null(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("Name cannot be null")
        return value


class AudioSessionCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=NAME_MAX)
    notes: str | None = Field(default=None, max_length=DESCRIPTION_MAX)
    # Omit to use the project's sample rate and bit depth.
    sample_rate: SampleRate | None = None
    bit_depth: BitDepth | None = None
    tempo_bpm: float | None = Field(default=None, gt=0, le=400)


class AudioSessionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: str
    name: str
    notes: str | None
    sample_rate: int
    bit_depth: int
    tempo_bpm: float | None
    # Bumped by every change to the session; see app.services.sessions.
    revision: int
    created_at: datetime
    updated_at: datetime


class WorkspaceFolder(BaseModel):
    name: WorkspaceFolderName
    path: str
    description: str


class ProjectRead(BaseModel):
    id: str
    name: str
    description: str | None
    settings: ProjectSettings
    workspace_path: str
    session_count: int
    created_at: datetime
    updated_at: datetime


class ProjectDetail(ProjectRead):
    sessions: list[AudioSessionRead]
    folders: list[WorkspaceFolder]


class ProjectPage(BaseModel):
    items: list[ProjectRead]
    total: int
    limit: int
    offset: int
