"""Request and response models for tracks, the master bus, analysis, and renders."""

from datetime import datetime
from itertools import pairwise
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.audio.analysis import AnalysisReport
from app.audio.automation import MAX_CHANGES, LevelChange, check_order
from app.audio.effects import EffectChain
from app.audio.io import AudioFormat, WriteFormat
from app.audio.routing import MAX_BUSES, Send
from app.audio.structure import NamedSection, SongStructure
from app.schemas.project import NAME_MAX, BitDepth, SampleRate

ROLE_MAX = 50
# Start offsets beyond an hour either way are almost certainly typos.
MAX_OFFSET_SECONDS = 3600.0
MAX_RENDER_SECONDS = 4 * 60 * 60.0

RenderKind = Literal["preview", "export"]
RenderStatus = Literal["queued", "running", "done", "failed"]


class TrackRead(BaseModel):
    id: int
    session_id: int
    position: int
    name: str
    role: str | None
    source_filename: str
    stored_filename: str
    file_path: str
    format: AudioFormat
    codec: str
    sample_rate: int
    channels: int
    frames: int
    duration_seconds: float
    bit_depth: int | None
    file_size: int
    sha256: str
    start_offset_seconds: float
    gain_db: float
    pan: float
    mute: bool
    solo: bool
    effects: EffectChain
    output_bus: str | None
    sends: list[Send]
    automation: list[LevelChange]
    # The same as (seconds, dB) corners with straight lines between them, for playback.
    level_curve: list[tuple[float, float]]
    analyzed: bool
    created_at: datetime
    updated_at: datetime


class TrackImportResult(BaseModel):
    tracks: list[TrackRead]
    # Things worth knowing that did not stop the import, such as resampling.
    warnings: list[str]


class TrackUpdate(BaseModel):
    """Change any mixer setting. ``effects`` replaces the whole chain, in order."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str | None = Field(default=None, min_length=1, max_length=NAME_MAX)
    role: str | None = Field(default=None, max_length=ROLE_MAX)
    position: int | None = Field(default=None, ge=0)
    start_offset_seconds: float | None = Field(
        default=None, ge=-MAX_OFFSET_SECONDS, le=MAX_OFFSET_SECONDS
    )
    gain_db: float | None = Field(default=None, ge=-96.0, le=24.0)
    pan: float | None = Field(default=None, ge=-1.0, le=1.0)
    mute: bool | None = None
    solo: bool | None = None
    effects: EffectChain | None = None
    # A bus of the session, or null for the master.
    output_bus: str | None = None
    sends: list[Send] | None = Field(default=None, max_length=MAX_BUSES)
    # Replaces all level changes, in time order.
    automation: list[LevelChange] | None = Field(default=None, max_length=MAX_CHANGES)

    @field_validator(
        "name",
        "position",
        "start_offset_seconds",
        "gain_db",
        "pan",
        "mute",
        "solo",
        "effects",
        "sends",
        "automation",
    )
    @classmethod
    def not_null(cls, value: object) -> object:
        if value is None:
            raise ValueError("Cannot be null")
        return value

    @field_validator("automation")
    @classmethod
    def in_order(cls, value: list[LevelChange]) -> list[LevelChange]:
        check_order(value)
        return value


class TrackAlignment(BaseModel):
    track_id: int
    start_offset_seconds: float = Field(ge=-MAX_OFFSET_SECONDS, le=MAX_OFFSET_SECONDS)


class AlignmentUpdate(BaseModel):
    """Set several start offsets at once, so stems move together in one change."""

    model_config = ConfigDict(extra="forbid")

    offsets: list[TrackAlignment] = Field(min_length=1)


class MasterBus(BaseModel):
    model_config = ConfigDict(extra="forbid")

    gain_db: float = Field(default=0.0, ge=-96.0, le=24.0)
    effects: EffectChain = Field(default_factory=list)

    @field_validator("effects")
    @classmethod
    def no_sidechain(cls, value: EffectChain) -> EffectChain:
        if any(effect.type == "sidechain" for effect in value):
            raise ValueError("A sidechain works on tracks, not on the master bus")
        return value


class BusCreate(BaseModel):
    """A new bus, and the tracks that should go through it from now on."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=100)
    gain_db: float = Field(default=0.0, ge=-96.0, le=24.0)
    track_ids: list[int] = Field(default_factory=list)


class BusUpdate(BaseModel):
    """Change any setting of a bus. ``effects`` replaces the whole chain, in order."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str | None = Field(default=None, min_length=1, max_length=100)
    gain_db: float | None = Field(default=None, ge=-96.0, le=24.0)
    mute: bool | None = None
    effects: EffectChain | None = None

    @field_validator("effects")
    @classmethod
    def no_sidechain(cls, value: EffectChain | None) -> EffectChain | None:
        if any(effect.type == "sidechain" for effect in value or []):
            raise ValueError("A sidechain works on tracks, not on a bus")
        return value

    @field_validator("name", "gain_db", "mute", "effects")
    @classmethod
    def not_null(cls, value: object) -> object:
        if value is None:
            raise ValueError("Cannot be null")
        return value


class SectionsUpdate(BaseModel):
    """All sections in time order. An empty list goes back to the estimated ones."""

    model_config = ConfigDict(extra="forbid")

    sections: list[NamedSection] = Field(max_length=100)

    @field_validator("sections")
    @classmethod
    def in_order(cls, value: list[NamedSection]) -> list[NamedSection]:
        for section in value:
            if section.end_seconds <= section.start_seconds:
                raise ValueError(f"{section.name} ends before it starts")
        for before, after in pairwise(value):
            if after.start_seconds < before.end_seconds:
                raise ValueError(f"{after.name} starts before {before.name} ends")
        if len({section.name.casefold() for section in value}) != len(value):
            raise ValueError("Two sections have the same name")
        return value


class StructureRead(BaseModel):
    # None until it was asked for, or after the tracks changed.
    estimate: SongStructure | None
    # The user's sections, or the estimated ones with plain names.
    sections: list[NamedSection]
    edited: bool


class RenderCreate(BaseModel):
    """Options for an offline render. Omitted values come from the session and project."""

    model_config = ConfigDict(extra="forbid")

    kind: RenderKind = "export"
    format: WriteFormat | None = None
    sample_rate: SampleRate | None = None
    bit_depth: BitDepth | None = None
    channels: Literal[1, 2] = 2
    start_seconds: float = Field(default=0.0, ge=0.0, le=MAX_RENDER_SECONDS)
    duration_seconds: float | None = Field(default=None, gt=0.0, le=MAX_RENDER_SECONDS)
    tail_seconds: float = Field(default=0.0, ge=0.0, le=30.0)


class RenderRead(BaseModel):
    id: str
    session_id: int
    kind: RenderKind
    status: RenderStatus
    format: WriteFormat
    sample_rate: int
    bit_depth: int
    channels: int
    start_seconds: float
    duration_seconds: float | None
    tail_seconds: float
    file_name: str | None
    file_path: str | None
    error: str | None
    analysis: AnalysisReport | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
