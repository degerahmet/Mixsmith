"""Request and response models for mastering sessions, candidates, and exports."""

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.audio.effects import Effect
from app.audio.mastering import (
    BasicControls,
    Evaluation,
    GainReduction,
    LoudnessOutcome,
    MasteringConfig,
    MasteringProfile,
    MasteringTargets,
    ReferenceOptions,
    StageName,
)
from app.audio.premaster import PremasterReport
from app.schemas.project import NAME_MAX, BitDepth, SampleRate

JobStatus = Literal["queued", "running", "done", "failed", "cancelled"]
MasteringStatus = Literal["preparing", "ready", "failed"]
SourceKind = Literal["session", "render", "track"]
MasterFormat = Literal["wav", "flac", "mp3"]
Tag = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=NAME_MAX)]


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MasteringCreate(_Request):
    """Start from exactly one source: a session's mix, a finished render, or a track."""

    name: Name | None = None
    session_id: int | None = None
    render_id: str | None = None
    track_id: int | None = None
    profile: str = "balanced"
    controls: BasicControls = Field(default_factory=BasicControls)
    targets: MasteringTargets | None = None
    reference_file: str | None = None
    reference_options: ReferenceOptions = Field(default_factory=ReferenceOptions)

    @model_validator(mode="after")
    def _one_source(self) -> "MasteringCreate":
        chosen = [v for v in (self.session_id, self.render_id, self.track_id) if v is not None]
        if len(chosen) != 1:
            raise ValueError("Send exactly one of session_id, render_id, or track_id")
        return self


class _Revisioned(_Request):
    # The settings revision last read. Stale values get a 409 instead of overwriting.
    expected_revision: int | None = None


class GenerateRequest(_Revisioned):
    """Rebuild the chain from the measurements. Omitted fields keep their value."""

    profile: str | None = None
    controls: BasicControls | None = None
    targets: MasteringTargets | None = None
    reference_file: str | None = None
    clear_reference: bool = False
    reference_options: ReferenceOptions | None = None


class TargetsUpdate(_Revisioned):
    # Send integrated_lufs: null to stop adjusting loudness.
    integrated_lufs: float | None = Field(default=None, ge=-30.0, le=-5.0)
    true_peak_dbtp: float = Field(default=-1.0, ge=-6.0, le=0.0)
    loudness_tolerance_lu: float = Field(default=0.5, ge=0.1, le=3.0)
    max_limiter_reduction_db: float = Field(default=4.0, ge=0.0, le=12.0)
    max_crest_loss_db: float = Field(default=4.0, ge=0.5, le=20.0)


class ConfigUpdate(_Revisioned):
    config: MasteringConfig


class EffectAdd(_Revisioned):
    effect: Effect
    stage: StageName = "corrective_eq"
    position: int | None = Field(default=None, ge=0)


class EffectUpdate(_Revisioned):
    changes: dict[str, Any] = Field(min_length=1)


class ReorderRequest(_Revisioned):
    order: list[str] = Field(max_length=32)


class UndoRequest(_Revisioned):
    pass


class MasteringRename(_Request):
    name: Name


class ProfileSave(_Request):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
    description: str = Field(default="", max_length=400)


class CandidateCreate(_Revisioned):
    """Omit the region to render the full track."""

    name: Name | None = None
    start_seconds: float | None = Field(default=None, ge=0.0)
    duration_seconds: float | None = Field(default=None, gt=0.0)


class AlternativesCreate(_Request):
    profiles: list[str] | None = Field(default=None, min_length=1, max_length=3)


class AcceptRequest(_Request):
    # Use this version although the mix has changed since.
    accept_stale: bool = False


class MasterExportCreate(AcceptRequest):
    format: MasterFormat = "wav"
    # Omit to keep the source's sample rate.
    sample_rate: SampleRate | None = None
    bit_depth: BitDepth | None = None
    file_name: str | None = Field(default=None, min_length=1, max_length=200)
    title: Tag | None = None
    artist: Tag | None = None
    album: Tag | None = None


class ExportVerification(BaseModel):
    sample_rate: int
    bit_depth: int | None
    channels: int
    duration_seconds: float
    integrated_lufs: float | None
    true_peak_dbtp: float
    sample_peak_dbfs: float
    clipped_samples: int
    file_size: int
    sha256: str


class MasterExportRead(BaseModel):
    id: str
    candidate_id: str
    status: JobStatus
    stage: str | None
    error: str | None
    format: MasterFormat
    sample_rate: int
    bit_depth: int | None
    file_name: str
    file_path: str
    verification: ExportVerification | None
    warnings: list[str]
    created_at: datetime
    finished_at: datetime | None


class CandidateRead(BaseModel):
    id: str
    mastering_id: str
    name: str
    status: JobStatus
    stage: str | None
    error: str | None
    # Both set for a region preview, whose measurements cover only that region.
    start_seconds: float | None
    duration_seconds: float | None
    source_revision: int | None
    settings_revision: int
    # The settings changed after this candidate was requested.
    outdated: bool
    config: MasteringConfig
    explanation: str
    analysis: PremasterReport | None
    evaluation: Evaluation | None
    gain_reduction: list[GainReduction]
    loudness: LoudnessOutcome | None
    finalized_at: datetime | None
    processing_seconds: float | None
    exports: list[MasterExportRead]
    created_at: datetime
    finished_at: datetime | None


class SourceInfo(BaseModel):
    format: str
    codec: str
    sample_rate: int
    channels: int
    bit_depth: int | None
    duration_seconds: float
    sha256: str


class MasteringSummary(BaseModel):
    id: str
    project_id: str
    name: str
    status: MasteringStatus
    error: str | None
    source_kind: SourceKind
    source_session_id: int | None
    source_render_id: str | None
    source_track_id: int | None
    source_revision: int | None
    # Why the source is out of date, or null while it is current.
    stale: str | None
    profile: str
    reference_file: str | None
    revision: int
    candidate_count: int
    created_at: datetime
    updated_at: datetime


class MasteringRead(MasteringSummary):
    source_info: SourceInfo | None
    source_analysis: PremasterReport | None
    controls: BasicControls
    reference_options: ReferenceOptions
    config: MasteringConfig | None
    can_undo: bool
    candidates: list[CandidateRead]


class ProfileRead(MasteringProfile):
    built_in: bool
