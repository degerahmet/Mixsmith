"""Typed inputs and outputs of the studio tools.

Ranges come from the same models the REST API and the audio engine use (effects,
mixer settings, render options), so a value an agent may send is exactly a value the
engine accepts.
"""

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, create_model, model_validator

from app.audio.analysis import AnalysisReport, ComparisonReport, MaskingReport
from app.audio.automation import DEFAULT_FADE_SECONDS, LevelChange
from app.audio.effects import (
    MAX_CHAIN_LENGTH,
    ChorusEffect,
    CompressorEffect,
    DeEsserEffect,
    DelayEffect,
    Effect,
    EffectChain,
    GateEffect,
    HighPassEffect,
    LimiterEffect,
    LowPassEffect,
    MultibandEffect,
    ParametricEQEffect,
    ReverbEffect,
    SaturationEffect,
    StereoWidthEffect,
)
from app.audio.io import AudioFormat, WriteFormat
from app.audio.routing import BUS_ID_PATTERN, Bus, Send
from app.audio.structure import Key, NamedSection, Tempo
from app.schemas.audio import MAX_RENDER_SECONDS, MasterBus, RenderKind, RenderStatus
from app.schemas.project import BitDepth, ProjectSettings, SampleRate
from app.services.mastering import MasteringMetrics
from app.services.references import ReferenceFile

ProjectId = Annotated[
    str,
    Field(
        min_length=1,
        max_length=36,
        pattern=r"^[0-9A-Fa-f-]+$",
        description="Project id, from list_projects",
    ),
]
SessionId = Annotated[int, Field(ge=1, description="Session id, from list_projects or get_session")]
TrackId = Annotated[int, Field(ge=1, description="Track id, from get_session or list_tracks")]
BusId = Annotated[
    str, Field(pattern=BUS_ID_PATTERN, description="Bus id, from get_session or create_bus")
]
RenderId = Annotated[
    str,
    Field(min_length=36, max_length=36, pattern=r"^[0-9a-f-]+$", description="Render id"),
]
Revision = Annotated[
    int,
    Field(
        ge=1,
        description=(
            "The session revision you last read (get_session, list_tracks, or the result of "
            "your previous change). The change is refused with a conflict if the session "
            "changed since; read it again and retry."
        ),
    ),
]
ReferenceName = Annotated[
    str,
    Field(
        min_length=1,
        max_length=255,
        description="Bare file name in the project's references/ folder (see get_session)",
    ),
]
WaitSeconds = Annotated[
    float,
    Field(
        ge=0.0,
        le=600.0,
        description="How long to wait for the render to finish; 0 returns at once",
    ),
]
EffectIndex = Annotated[
    int, Field(ge=0, lt=MAX_CHAIN_LENGTH, description="Position of the effect in the chain, from 0")
]
EffectType = Literal[
    "gain", "pan", "highpass", "lowpass", "eq", "compressor", "limiter", "reverb", "saturation",
    "stereo_width", "deesser", "gate", "delay", "chorus", "multiband", "sidechain",
]  # fmt: skip


class ToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


# Inputs


class NoInput(ToolInput):
    pass


class ProjectInput(ToolInput):
    project_id: ProjectId


class SessionInput(ProjectInput):
    session_id: SessionId


class TrackDetailsInput(ProjectInput):
    track_id: TrackId


class AnalyzeTrackInput(ProjectInput):
    track_id: TrackId
    processed: bool = Field(
        default=False,
        description="Measure the track after its effect chain, gain, and pan instead of the "
        "untouched original",
    )
    refresh: bool = Field(default=False, description="Measure the original again, not the cache")


class AnalyzeMixInput(SessionInput):
    start_seconds: float = Field(default=0.0, ge=0.0, le=MAX_RENDER_SECONDS)
    duration_seconds: float | None = Field(
        default=None,
        gt=0.0,
        le=MAX_RENDER_SECONDS,
        description="Length to analyze; omit for the whole mix",
    )


class AnalyzeReferenceInput(ProjectInput):
    file_name: ReferenceName


class MaskingInput(SessionInput):
    processed: bool = Field(
        default=True, description="Measure tracks after their chains, gain, and pan"
    )


class TrackChangeBase(ProjectInput):
    track_id: TrackId
    expected_revision: Revision


class SetGainInput(TrackChangeBase):
    gain_db: float = Field(ge=-96.0, le=24.0, description="Track fader gain in dB (0 is unity)")


class SetPanInput(TrackChangeBase):
    pan: float = Field(ge=-1.0, le=1.0, description="-1 is hard left, 0 center, 1 hard right")


class SetMuteInput(TrackChangeBase):
    mute: bool


class SetSoloInput(TrackChangeBase):
    solo: bool


class SetTrackOutputInput(TrackChangeBase):
    bus_id: str | None = Field(
        default=None,
        pattern=BUS_ID_PATTERN,
        description="The bus the track goes through. Omit to send it straight to the master",
    )


class SetTrackSendInput(TrackChangeBase):
    bus_id: BusId
    level_db: float = Field(
        default=-12.0, ge=-60.0, le=12.0, description="Send level in dB, after the track's fader"
    )
    remove: bool = Field(default=False, description="Remove the send instead of setting it")


class SetSectionLevelInput(SessionInput):
    expected_revision: Revision
    track_ids: list[TrackId] = Field(
        min_length=1, max_length=200, description="Every track that changes; all for the whole mix"
    )
    section: str | None = Field(
        default=None, max_length=60, description="Name of a section from analyze_structure"
    )
    start_seconds: float | None = Field(
        default=None, ge=0.0, le=36_000.0, description="Instead of section, with end_seconds"
    )
    end_seconds: float | None = Field(default=None, gt=0.0, le=36_000.0)
    gain_db: float = Field(
        ge=-60.0,
        le=12.0,
        description="Level in that part, added to the fader. 0 removes the change",
    )
    fade_seconds: float = Field(
        default=DEFAULT_FADE_SECONDS, ge=0.005, le=10.0, description="Length of the transition"
    )

    @model_validator(mode="after")
    def one_place(self) -> "SetSectionLevelInput":
        times = (self.start_seconds is not None, self.end_seconds is not None)
        if any(times) != all(times) or (self.section is not None) == any(times):
            raise ValueError("Give section, or start_seconds and end_seconds")
        return self


class CreateBusInput(SessionInput):
    expected_revision: Revision
    name: str = Field(min_length=1, max_length=100, description="Such as Drums or Vocal reverb")
    track_ids: list[TrackId] = Field(
        default_factory=list,
        max_length=200,
        description="Tracks that go through the bus from now on (a group). Leave empty for an "
        "effect bus that tracks send to",
    )


class UpdateBusInput(SessionInput):
    expected_revision: Revision
    bus_id: BusId
    name: str | None = Field(default=None, min_length=1, max_length=100)
    gain_db: float | None = Field(default=None, ge=-96.0, le=24.0, description="Bus fader in dB")
    mute: bool | None = None

    @model_validator(mode="after")
    def something(self) -> "UpdateBusInput":
        if self.name is None and self.gain_db is None and self.mute is None:
            raise ValueError("Give name, gain_db, or mute")
        return self


class RemoveBusInput(SessionInput):
    expected_revision: Revision
    bus_id: BusId


class EffectTarget(ProjectInput):
    track_id: int | None = Field(
        default=None, ge=1, description="Edit this track's chain. Omit to edit a master bus."
    )
    session_id: int | None = Field(
        default=None,
        ge=1,
        description="Edit this session's master bus chain. Use instead of track_id.",
    )
    bus_id: str | None = Field(
        default=None,
        pattern=BUS_ID_PATTERN,
        description="With session_id: edit this bus's chain, not the master's",
    )
    expected_revision: Revision

    @model_validator(mode="after")
    def one_target(self) -> "EffectTarget":
        if (self.track_id is None) == (self.session_id is None):
            raise ValueError("Give either track_id (a track's chain) or session_id (master bus)")
        if self.bus_id is not None and self.track_id is not None:
            raise ValueError("A bus chain needs session_id and bus_id, without track_id")
        return self


class ApplyEffectBase(EffectTarget):
    position: int | None = Field(
        default=None,
        ge=0,
        lt=MAX_CHAIN_LENGTH,
        description="Insert at this chain position; omit to add at the end",
    )


def _effect_input(name: str, effect: type[BaseModel], doc: str) -> type[ApplyEffectBase]:
    """The target fields plus every setting of ``effect``, with the effect's own ranges."""
    fields: dict[str, Any] = {
        key: (info.annotation, info) for key, info in effect.model_fields.items() if key != "type"
    }
    model: type[ApplyEffectBase] = create_model(
        name, __base__=ApplyEffectBase, __doc__=doc, **fields
    )
    return model


ApplyEQInput = _effect_input("ApplyEQInput", ParametricEQEffect, "Add a parametric EQ")
ApplyCompressionInput = _effect_input("ApplyCompressionInput", CompressorEffect, "Add a compressor")
ApplyLimiterInput = _effect_input("ApplyLimiterInput", LimiterEffect, "Add a limiter")
ApplyReverbInput = _effect_input("ApplyReverbInput", ReverbEffect, "Add a reverb")
ApplyHighPassInput = _effect_input("ApplyHighPassInput", HighPassEffect, "Add a high-pass filter")
ApplyLowPassInput = _effect_input("ApplyLowPassInput", LowPassEffect, "Add a low-pass filter")
ApplySaturationInput = _effect_input("ApplySaturationInput", SaturationEffect, "Add saturation")
ApplyStereoWidthInput = _effect_input("ApplyStereoWidthInput", StereoWidthEffect, "Add width")
ApplyDeEsserInput = _effect_input("ApplyDeEsserInput", DeEsserEffect, "Add a de-esser")
ApplyGateInput = _effect_input("ApplyGateInput", GateEffect, "Add a gate")
ApplyDelayInput = _effect_input("ApplyDelayInput", DelayEffect, "Add a delay")
ApplyChorusInput = _effect_input("ApplyChorusInput", ChorusEffect, "Add a chorus")
ApplyMultibandInput = _effect_input("ApplyMultibandInput", MultibandEffect, "Add a multiband")


class ApplySidechainInput(TrackChangeBase):
    """Duck a track while another one plays."""

    track_id: int = Field(ge=1, description="The track to turn down, such as the bass")
    source_track_id: int = Field(ge=1, description="The track that triggers it, such as the kick")
    threshold_db: float = Field(
        default=-30.0, ge=-60.0, le=0.0, description="Peak level of the source to react to, dBFS"
    )
    ratio: float = Field(default=4.0, ge=1.0, le=20.0, description="Strength above the threshold")
    max_reduction_db: float = Field(
        default=6.0, ge=0.0, le=48.0, description="Never turn down by more than this, dB"
    )
    attack_ms: float = Field(default=5.0, ge=0.1, le=200.0, description="Attack time in ms")
    release_ms: float = Field(default=120.0, ge=5.0, le=2_000.0, description="Release time in ms")


class UpdateEffectInput(EffectTarget):
    index: EffectIndex
    changes: dict[str, Any] = Field(
        min_length=1,
        description='Settings to change, by name, e.g. {"threshold_db": -20} or '
        '{"enabled": false}. For an EQ, send the full new "bands" list.',
    )
    effect_type: EffectType | None = Field(
        default=None, description="The type you expect at index; refused if it differs"
    )


class RemoveEffectInput(EffectTarget):
    index: EffectIndex
    effect_type: EffectType | None = Field(
        default=None, description="The type you expect at index; refused if it differs"
    )


class RenderPreviewInput(SessionInput):
    start_seconds: float = Field(default=0.0, ge=0.0, le=MAX_RENDER_SECONDS)
    duration_seconds: float = Field(
        default=30.0, gt=0.0, le=600.0, description="Preview length in seconds"
    )
    format: WriteFormat | None = Field(default=None, description="Omit for the project default")
    expected_revision: int | None = Field(
        default=None,
        ge=1,
        description="If given, refuse to render when the session changed since this revision",
    )
    wait_seconds: WaitSeconds = 120.0


class ExportAudioInput(SessionInput):
    expected_revision: Revision
    format: WriteFormat | None = Field(default=None, description="Omit for the project default")
    sample_rate: SampleRate | None = Field(default=None, description="Omit for the session rate")
    bit_depth: BitDepth | None = Field(default=None, description="Omit for the session bit depth")
    channels: Literal[1, 2] = 2
    start_seconds: float = Field(default=0.0, ge=0.0, le=MAX_RENDER_SECONDS)
    duration_seconds: float | None = Field(
        default=None, gt=0.0, le=MAX_RENDER_SECONDS, description="Omit to export to the end"
    )
    tail_seconds: float = Field(
        default=0.0, ge=0.0, le=30.0, description="Extra time so reverb and release tails ring out"
    )
    wait_seconds: WaitSeconds = 300.0


class GetRenderInput(ProjectInput):
    render_id: RenderId
    wait_seconds: WaitSeconds = 0.0


class CancelRenderInput(ProjectInput):
    render_id: RenderId


class RenderSource(ToolInput):
    kind: Literal["render"]
    render_id: RenderId


class TrackSource(ToolInput):
    kind: Literal["track"]
    track_id: TrackId
    processed: bool = Field(default=False, description="After the track's chain, gain, and pan")


class ReferenceSource(ToolInput):
    kind: Literal["reference"]
    file_name: ReferenceName


class MixSource(ToolInput):
    kind: Literal["mix"]
    session_id: SessionId
    start_seconds: float = Field(default=0.0, ge=0.0, le=MAX_RENDER_SECONDS)
    duration_seconds: float | None = Field(default=None, gt=0.0, le=MAX_RENDER_SECONDS)


AudioSource = Annotated[
    RenderSource | TrackSource | ReferenceSource | MixSource,
    Field(
        discriminator="kind",
        description="A finished render, a track, a reference file, or the live session mix",
    ),
]


class CompareInput(ProjectInput):
    a: AudioSource = Field(description="The version to compare against (the baseline)")
    b: AudioSource = Field(description="The new version; differences are b minus a")


class MasteringInput(ProjectInput):
    source: AudioSource = Field(
        description="Usually a finished export (render) or the live mix of a session"
    )


# Outputs


class SessionSummary(BaseModel):
    id: int
    name: str
    revision: int
    sample_rate: int
    bit_depth: int
    tempo_bpm: float | None
    track_count: int


class ProjectSummary(BaseModel):
    id: str
    name: str
    description: str | None
    settings: ProjectSettings
    sessions: list[SessionSummary]


class ProjectList(BaseModel):
    projects: list[ProjectSummary]


class TrackInfo(BaseModel):
    id: int
    session_id: int
    position: int
    name: str
    role: str | None
    source_filename: str
    format: AudioFormat
    sample_rate: int
    channels: int
    bit_depth: int | None
    duration_seconds: float
    start_offset_seconds: float
    gain_db: float
    pan: float
    mute: bool
    solo: bool
    effects: EffectChain
    # The bus the track goes through; null is the master.
    output_bus: str | None
    sends: list[Send]
    automation: list[LevelChange]
    analyzed: bool


class RenderInfo(BaseModel):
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
    session_revision: int | None
    # Path inside the project workspace, such as "exports/Main-mix-export-....wav".
    file: str | None
    error: str | None
    created_at: datetime
    finished_at: datetime | None


class SessionDetail(BaseModel):
    project_id: str
    project_name: str
    id: int
    name: str
    revision: int
    sample_rate: int
    bit_depth: int
    tempo_bpm: float | None
    master: MasterBus
    buses: list[Bus]
    tracks: list[TrackInfo]
    references: list[ReferenceFile]
    recent_renders: list[RenderInfo]


class TrackDetails(BaseModel):
    project_id: str
    session_id: int
    revision: int
    track: "TrackInfo"
    # Measurements of the untouched original, if it was analyzed before.
    analysis: AnalysisReport | None


class TrackList(BaseModel):
    project_id: str
    session_id: int
    revision: int
    tracks: list[TrackInfo]


class TrackAnalysis(BaseModel):
    project_id: str
    track_id: int
    processed: bool
    analysis: AnalysisReport


class MixAnalysis(BaseModel):
    project_id: str
    session_id: int
    revision: int
    analysis: AnalysisReport


class StructureResult(BaseModel):
    project_id: str
    session_id: int
    # Estimates, not facts: half or double tempo and relative keys are common mistakes.
    tempo: Tempo | None
    key: Key | None
    sections: list[NamedSection]
    sections_named_by_user: bool


class ReferenceAnalysis(BaseModel):
    project_id: str
    file_name: str
    analysis: AnalysisReport


class MaskingResult(BaseModel):
    project_id: str
    session_id: int
    revision: int
    processed: bool
    masking: MaskingReport


class TrackChange(BaseModel):
    project_id: str
    session_id: int
    revision: int
    track: TrackInfo


class TrackLevels(BaseModel):
    id: int
    name: str
    automation: list[LevelChange]


class SectionLevelChange(BaseModel):
    project_id: str
    session_id: int
    revision: int
    start_seconds: float
    end_seconds: float
    gain_db: float
    tracks: list[TrackLevels]


class BusChange(BaseModel):
    project_id: str
    session_id: int
    revision: int
    action: Literal["created", "updated", "removed"]
    bus: Bus
    # Tracks that go through the bus now.
    track_ids: list[int]


class EffectChange(BaseModel):
    project_id: str
    session_id: int
    revision: int
    target: Literal["track", "bus", "master"]
    track_id: int | None
    bus_id: str | None = None
    index: int
    action: Literal["added", "updated", "removed"]
    effect: Effect
    chain: EffectChain


class RenderResult(BaseModel):
    project_id: str
    finished: bool
    render: RenderInfo
    analysis: AnalysisReport | None
    mastering: MasteringMetrics | None


class ComparisonResult(BaseModel):
    project_id: str
    a: str
    b: str
    comparison: ComparisonReport


class MasteringResult(BaseModel):
    project_id: str
    source: str
    metrics: MasteringMetrics
