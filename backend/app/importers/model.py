"""The common form of an imported project."""

from typing import Literal

from pydantic import BaseModel, Field

from app.audio.effects import Effect

SourceFormat = Literal["audio", "reaper", "dawproject", "ableton"]
TrackKind = Literal["audio", "group", "return", "instrument"]
# kept: the same in Mixsmith. changed: carried over, but not identical. lost: not carried over.
FindingLevel = Literal["kept", "changed", "lost"]
PanLaw = Literal["balance", "constant_power"]

MAX_TRACKS = 500
MAX_CLIPS = 20_000


class ProjectImportError(Exception):
    """The files cannot be imported. The message is shown to the user."""


class Finding(BaseModel):
    level: FindingLevel
    area: Literal["audio", "clips", "mixer", "effects", "routing", "automation", "timing", "tracks"]
    message: str
    track: str | None = None


class Plugin(BaseModel):
    """An effect or instrument in the source project. Kept for reference, never loaded."""

    name: str
    format: str
    vendor: str | None = None
    enabled: bool = True
    # True when an equivalent Mixsmith effect was created from it.
    mapped: bool = False
    parameters: dict[str, float | bool | str] = Field(default_factory=dict)


class Clip(BaseModel):
    """A piece of an audio file on the timeline. Times are in seconds."""

    # The file as the project names it.
    asset: str
    start: float
    length: float
    source_start: float = 0.0
    gain_db: float = 0.0
    fade_in: float = 0.0
    fade_out: float = 0.0
    # Seconds of audio used for each second on the timeline.
    rate: float = 1.0
    keep_pitch: bool = True
    pitch_semitones: float = 0.0
    # Part of the file that repeats once playback reaches its end.
    loop_start: float | None = None
    loop_end: float | None = None


class SourceTrack(BaseModel):
    key: str
    name: str
    kind: TrackKind = "audio"
    parent: str | None = None
    gain_db: float = 0.0
    pan: float = 0.0
    mute: bool = False
    solo: bool = False
    clips: list[Clip] = Field(default_factory=list)
    plugins: list[Plugin] = Field(default_factory=list)
    effects: list[Effect] = Field(default_factory=list)
    sends: list[str] = Field(default_factory=list)
    # Names of automated settings.
    automation: list[str] = Field(default_factory=list)


class SourceProject(BaseModel):
    format: SourceFormat
    application: str
    version: str | None = None
    tempo: float | None = None
    time_signature: str | None = None
    sample_rate: int | None = None
    pan_law: PanLaw = "balance"
    tracks: list[SourceTrack] = Field(default_factory=list)
    master_gain_db: float = 0.0
    master_plugins: list[Plugin] = Field(default_factory=list)
    master_effects: list[Effect] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)


def check_size(project: SourceProject) -> None:
    if len(project.tracks) > MAX_TRACKS:
        raise ProjectImportError(f"The project has more than {MAX_TRACKS} tracks")
    if sum(len(track.clips) for track in project.tracks) > MAX_CLIPS:
        raise ProjectImportError(f"The project has more than {MAX_CLIPS} clips")
