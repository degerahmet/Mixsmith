"""From a source project to the tracks Mixsmith creates, with everything that changes."""

import math
from collections.abc import Callable, Mapping

from pydantic import BaseModel, Field

from app.audio.effects import MAX_CHAIN_LENGTH, Effect
from app.audio.io import MAX_DURATION_SECONDS, AudioInfo
from app.importers.model import (
    Clip,
    Finding,
    PanLaw,
    Plugin,
    ProjectImportError,
    SourceProject,
    SourceTrack,
)
from app.importers.units import MAX_DB, MIN_DB, clamp

# Shorter fades at the edges of a whole file only prevent clicks.
EDGE_FADE_SECONDS = 0.02
_TINY = 1e-3

# (level, area, message, track)
_Note = Callable[[str, str, str, str | None], None]


class PlannedTrack(BaseModel):
    name: str
    gain_db: float = 0.0
    pan: float = 0.0
    mute: bool = False
    solo: bool = False
    group: str | None = None
    # Clips that can be heard: found, and within their file.
    clips: list[Clip] = Field(default_factory=list)
    clip_count: int = 0
    missing: list[str] = Field(default_factory=list)
    plugins: list[Plugin] = Field(default_factory=list)
    effects: list[Effect] = Field(default_factory=list)
    # The original file is used as it is. Otherwise the clips become one new stem.
    direct: bool = False

    @property
    def start(self) -> float:
        return min((clip.start for clip in self.clips), default=0.0)

    @property
    def end(self) -> float:
        return max((clip.start + clip.length for clip in self.clips), default=0.0)


class ImportPlan(BaseModel):
    tracks: list[PlannedTrack]
    findings: list[Finding]


def _names(items: list[str], limit: int = 6) -> str:
    unique = list(dict.fromkeys(items))
    shown = ", ".join(unique[:limit])
    return f"{shown}, and {len(unique) - limit} more" if len(unique) > limit else shown


def _fit(clip: Clip, info: AudioInfo) -> Clip | None:
    """Limit a clip to the audio its file has."""
    if clip.start < 0:
        cut = -clip.start
        clip = clip.model_copy(
            update={
                "start": 0.0,
                "length": clip.length - cut,
                "source_start": clip.source_start + cut * clip.rate,
                "fade_in": 0.0,
            }
        )
    if clip.loop_start is None:
        available = (info.duration_seconds - clip.source_start) / clip.rate
        if clip.length > available:
            clip = clip.model_copy(update={"length": available})
    elif clip.source_start >= info.duration_seconds:
        clip = clip.model_copy(update={"source_start": clip.source_start % info.duration_seconds})
    return clip if clip.length > 1e-6 else None


def is_whole_file(clip: Clip, info: AudioInfo) -> bool:
    return (
        clip.rate == 1.0
        and clip.pitch_semitones == 0
        and clip.source_start < _TINY
        and abs(clip.length - info.duration_seconds) < _TINY
        and max(clip.fade_in, clip.fade_out) <= EDGE_FADE_SECONDS
    )


def channel_gain_db(pan: float, channels: int, law: PanLaw) -> float:
    """Extra gain that makes a track as loud as in the source program.

    Mixsmith plays a centred mono file 3 dB lower on each side. The programs read here play
    it at full level, and keep that level (balance) or rise by 3 dB (constant power)
    towards one side.
    """
    if channels != 1:
        return 0.0
    if law == "constant_power":
        return 20 * math.log10(math.sqrt(2))
    theta = (pan + 1) * math.pi / 4
    return -20 * math.log10(max(math.cos(theta), math.sin(theta)))


def build(
    project: SourceProject, found: Mapping[str, str], infos: Mapping[str, AudioInfo]
) -> ImportPlan:
    """Work out the tracks. ``found`` maps references to files, ``infos`` files to audio."""
    findings = list(project.findings)
    by_key = {track.key: track for track in project.tracks}
    planned: list[PlannedTrack] = []

    def note(level: str, area: str, message: str, track: str | None = None) -> None:
        findings.append(
            Finding.model_validate(
                {"level": level, "area": area, "message": message, "track": track}
            )
        )

    def ancestors(track: SourceTrack) -> list[SourceTrack]:
        chain: list[SourceTrack] = []
        parent = by_key.get(track.parent or "")
        while parent is not None and parent not in chain and len(chain) < 64:
            chain.append(parent)
            parent = by_key.get(parent.parent or "")
        return chain

    used_groups: set[str] = set()
    for track in project.tracks:
        _describe_losses(track, note)
        if not track.clips:
            if track.kind == "instrument":
                note(
                    "lost",
                    "tracks",
                    "An instrument track has no audio. Render it to a stem and import that.",
                    track.name,
                )
            elif track.kind == "audio":
                note("lost", "tracks", "The track is empty, so it was left out.", track.name)
            continue
        groups = ancestors(track)
        used_groups.update(group.key for group in groups)
        clips: list[Clip] = []
        missing: list[str] = []
        for clip in track.clips:
            info = infos.get(found.get(clip.asset, ""))
            if info is None:
                missing.append(clip.asset)
                continue
            fitted = _fit(clip, info)
            if fitted is None:
                note("lost", "clips", "A clip lies outside its audio file.", track.name)
                continue
            if fitted.start + fitted.length > MAX_DURATION_SECONDS:
                raise ProjectImportError("The project is longer than 4 hours")
            clips.append(fitted)
        gain = track.gain_db + sum(group.gain_db for group in groups)
        # Only filters and equalizers are rebuilt. They are linear, so the same ones on every
        # track of a group sound like one on the group.
        effects = list(track.effects)
        for group in groups:
            if len(effects) + len(group.effects) > MAX_CHAIN_LENGTH:
                note("lost", "effects", f"No room for the effects of {group.name}.", track.name)
                continue
            effects += group.effects
        item = PlannedTrack(
            name=track.name,
            pan=track.pan,
            mute=track.mute or any(group.mute for group in groups),
            solo=track.solo or any(group.solo for group in groups),
            group=groups[0].name if groups else None,
            clips=clips,
            clip_count=len(track.clips),
            missing=list(dict.fromkeys(missing)),
            plugins=track.plugins,
            effects=effects,
        )
        if len(clips) == 1 and not missing:
            clip = clips[0]
            if is_whole_file(clip, infos[found[clip.asset]]):
                # The level of the only clip moves to the fader, and the file stays untouched.
                item.direct = True
                gain += clip.gain_db
        if gain > MAX_DB:
            note("changed", "mixer", f"Its level was limited to +{MAX_DB:g} dB.", track.name)
        item.gain_db = clamp(gain, MIN_DB, MAX_DB)
        if any(clip.rate != 1.0 or clip.pitch_semitones for clip in clips):
            note(
                "changed",
                "timing",
                "Clips were stretched or tuned by Mixsmith, so they can sound a little different.",
                track.name,
            )
        planned.append(item)

    for key in used_groups:
        group = by_key[key]
        if group.pan:
            note("lost", "mixer", "Pan of a group is not carried over.", group.name)
    grouped = [by_key[key].name for key in used_groups]
    if grouped:
        note("changed", "routing", f"Group levels were added to their tracks: {_names(grouped)}.")
    with_effects = [by_key[key].name for key in used_groups if by_key[key].effects]
    if with_effects:
        note(
            "changed",
            "effects",
            f"Group effects were added to their tracks: {_names(with_effects)}.",
        )
    if project.master_plugins:
        _plugins_lost(project.master_plugins, "Master", note)
    if any(track.pan for track in planned):
        note("changed", "mixer", "Pan positions are the same, but the pan curves differ a little.")
    count = sum(len(track.clips) for track in planned)
    if count:
        note(
            "kept", "clips", f"Position and length of {count} {'clip' if count == 1 else 'clips'}."
        )
        note("kept", "mixer", "Volume, pan, mute, and solo of every imported track.")
    return ImportPlan(tracks=planned, findings=_unique(findings))


def _plugins_lost(plugins: list[Plugin], track: str, note: _Note) -> None:
    mapped = [plugin.name for plugin in plugins if plugin.mapped]
    lost = [plugin.name for plugin in plugins if not plugin.mapped]
    if mapped:
        note("changed", "effects", f"Rebuilt with Mixsmith effects: {_names(mapped)}.", track)
    if lost:
        note("lost", "effects", f"Plugins are not carried over: {_names(lost)}.", track)


def _describe_losses(track: SourceTrack, note: _Note) -> None:
    if track.kind == "return":
        note("lost", "routing", "Return tracks are not carried over.", track.name)
    if track.plugins:
        _plugins_lost(track.plugins, track.name, note)
    if track.sends:
        note("lost", "routing", f"Sends are not carried over: {_names(track.sends)}.", track.name)
    if track.automation:
        note(
            "lost",
            "automation",
            f"Automation is not carried over: {_names(track.automation)}.",
            track.name,
        )


def _unique(findings: list[Finding]) -> list[Finding]:
    seen: dict[tuple[str, str | None, str], Finding] = {}
    for finding in findings:
        seen.setdefault((finding.level, finding.track, finding.message), finding)
    order = {"lost": 0, "changed": 1, "kept": 2}
    return sorted(seen.values(), key=lambda finding: order[finding.level])
