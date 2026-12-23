"""Importing existing projects: inspect first, then confirm."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.importers.model import Finding, Plugin, SourceFormat

ImportKind = Literal["mix", "stems", "project"]
TrackStatus = Literal["ready", "partial", "missing"]


class ImportedFile(BaseModel):
    # As the user gave it, with folders.
    path: str
    size: int
    # None for project files and for audio that cannot be read.
    duration_seconds: float | None = None
    sample_rate: int | None = None
    channels: int | None = None
    error: str | None = None


class ImportTrack(BaseModel):
    name: str
    group: str | None
    status: TrackStatus
    start_offset_seconds: float
    duration_seconds: float
    gain_db: float
    pan: float
    mute: bool
    solo: bool
    clips: int
    # True when several clips become one new stem. False: the original file is used.
    rendered: bool
    plugins: list[Plugin]


class MissingAsset(BaseModel):
    # The file as the project names it.
    reference: str
    tracks: list[str]
    # Files with the same name, when more than one fits.
    candidates: list[str]


class ImportInspection(BaseModel):
    id: str
    kind: ImportKind
    format: SourceFormat
    application: str
    version: str | None
    suggested_name: str
    tempo: float | None
    time_signature: str | None
    sample_rate: int
    duration_seconds: float
    tracks: list[ImportTrack]
    missing: list[MissingAsset]
    files: list[ImportedFile]
    findings: list[Finding]
    # False when no track has audio that can be used.
    ready: bool


class ImportCommit(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=200)
    # Files chosen by hand for references that were missing or unclear.
    relink: dict[str, str] = Field(default_factory=dict, max_length=2_000)
    # Import although some audio is missing. Those clips are silent.
    allow_missing: bool = False


class ImportRelink(BaseModel):
    model_config = ConfigDict(extra="forbid")

    relink: dict[str, str] = Field(default_factory=dict, max_length=2_000)


class ImportReport(BaseModel):
    """What was imported, kept with the session."""

    kind: ImportKind
    format: SourceFormat
    application: str
    version: str | None
    source_name: str
    tempo: float | None
    time_signature: str | None
    findings: list[Finding]
    # Effects of the source project by track, for reference.
    plugins: dict[str, list[Plugin]]
    master_plugins: list[Plugin]
    missing: list[str]


class ImportResult(BaseModel):
    project_id: str
    session_id: int
    track_count: int
    report: ImportReport
    warnings: list[str]
