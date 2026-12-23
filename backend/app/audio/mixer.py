"""Deterministic offline multitrack rendering.

For each audible track: decode, convert to the mix sample rate, run its effect chain,
apply its gain, level automation, and pan (which makes it stereo), and place it on the
timeline at its start offset. Tracks sum into the master, or into a bus that has its own
chain and gain first; a send adds a copy of the track to another bus. The sum then goes
through the master gain and master chain.

The mix is always built from time zero, then the requested window is cut out. That way a
preview of the chorus sounds exactly like the chorus in the full export, even with
compressors or reverbs on the master that depend on what came before.

Sidechains are resolved first: each track that triggers one is processed once to measure
its level, whether or not it is audible, and only that level is kept in memory.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from app.audio import dsp, dynamics, io
from app.audio.automation import LevelChange, apply_automation
from app.audio.effects import Effect, SidechainEffect, SidechainInput, apply_chain
from app.audio.routing import Bus, Send
from app.audio.types import AudioBuffer, AudioError

Loader = Callable[[Path], tuple[AudioBuffer, int]]


@dataclass(frozen=True)
class MixTrack:
    """One track as the mixer sees it."""

    path: Path
    name: str = ""
    # Where the file's first sample lands on the timeline. Negative trims the start.
    start_offset_seconds: float = 0.0
    gain_db: float = 0.0
    pan: float = 0.0
    mute: bool = False
    solo: bool = False
    effects: Sequence[Effect] = field(default_factory=tuple)
    # What sidechain effects of other tracks call this one (its stored file name).
    key: str = ""
    # The bus this track goes through, or None for the master. An unknown id is the master.
    output_bus: str | None = None
    # Copies sent to other buses, after the fader and pan.
    sends: Sequence[Send] = field(default_factory=tuple)
    # Level changes over time, on top of the fader.
    automation: Sequence[LevelChange] = field(default_factory=tuple)


@dataclass(frozen=True)
class MasterBus:
    gain_db: float = 0.0
    effects: Sequence[Effect] = field(default_factory=tuple)


@dataclass(frozen=True)
class RenderOptions:
    sample_rate: int = 48_000
    channels: int = 2
    start_seconds: float = 0.0
    # None renders to the end of the last audible track, plus the tail.
    duration_seconds: float | None = None
    # Extra time after the last track so reverb and release tails ring out.
    tail_seconds: float = 0.0


def audible(tracks: Sequence[MixTrack]) -> list[MixTrack]:
    """Tracks that sound: when any track is soloed, only soloed ones; muted never sound."""
    soloing = any(track.solo and not track.mute for track in tracks)
    return [track for track in tracks if not track.mute and (track.solo or not soloing)]


def _load(track: MixTrack, sample_rate: int, loader: Loader) -> AudioBuffer:
    """Decode and resample. At most stereo."""
    audio, source_rate = loader(track.path)
    audio = dsp.resample(audio, source_rate, sample_rate)
    return dsp.to_channels(audio, 2) if audio.shape[0] > 2 else audio


def _with_tail(audio: AudioBuffer, tail_seconds: float, sample_rate: int) -> AudioBuffer:
    """Silence after the audio, for effects to ring out into."""
    if tail_seconds <= 0:
        return audio
    tail = np.zeros((audio.shape[0], round(tail_seconds * sample_rate)), dtype=np.float32)
    return np.concatenate([audio, tail], axis=1)


def sidechain_keys(
    wanted: Sequence[MixTrack],
    tracks: Sequence[MixTrack],
    sample_rate: int,
    *,
    tail_seconds: float = 0.0,
    loader: Loader = io.load,
) -> dict[str, dynamics.SidechainKey]:
    """The levels that the sidechain effects of ``wanted`` listen to, taken from ``tracks``.

    A key goes through its own chain without sidechains, so two tracks can duck each other
    without a loop. ``tail_seconds`` is the render's, so an echo that rings out after the
    source file still ducks the others.
    """
    names = {
        effect.source
        for track in wanted
        for effect in track.effects
        if isinstance(effect, SidechainEffect) and effect.enabled and effect.source
    }
    keys = {}
    for track in tracks:
        if track.key in names:
            chain = [e for e in track.effects if not isinstance(e, SidechainEffect)]
            audio = _with_tail(_load(track, sample_rate, loader), tail_seconds, sample_rate)
            audio = apply_chain(chain, audio, sample_rate)
            keys[track.key] = dynamics.SidechainKey(
                peaks=dynamics.held_peaks(audio, sample_rate),
                offset=round(track.start_offset_seconds * sample_rate),
            )
    return keys


def prepare_track(
    track: MixTrack,
    sample_rate: int,
    *,
    tail_seconds: float = 0.0,
    keys: Mapping[str, dynamics.SidechainKey] | None = None,
    loader: Loader = io.load,
) -> AudioBuffer:
    """Decode, resample, run the chain, and apply gain, automation, and pan. Returns stereo."""
    audio = _with_tail(_load(track, sample_rate, loader), tail_seconds, sample_rate)
    offset = round(track.start_offset_seconds * sample_rate)
    sidechain = SidechainInput(keys or {}, offset)
    audio = apply_chain(track.effects, audio, sample_rate, sidechain=sidechain)
    audio = dsp.apply_gain(audio, track.gain_db)
    audio = apply_automation(audio, track.automation, sample_rate, offset)
    return dsp.pan(audio, track.pan)


def _add(target: np.ndarray, audio: AudioBuffer, offset: int, gain: float = 1.0) -> None:
    """Sum ``audio`` into ``target``, clipped to the timeline ``[0, target length)``."""
    src_start = max(0, -offset)
    dst_start = max(0, offset)
    length = min(audio.shape[1] - src_start, target.shape[1] - dst_start)
    if length > 0:
        target[:, dst_start : dst_start + length] += gain * audio[:, src_start : src_start + length]


def render(
    tracks: Sequence[MixTrack],
    master: MasterBus,
    options: RenderOptions,
    *,
    buses: Sequence[Bus] = (),
    loader: Loader = io.load,
) -> AudioBuffer:
    """Mix tracks into one buffer shaped ``(options.channels, frames)``."""
    if options.channels not in (1, 2):
        raise AudioError("Renders are mono or stereo")
    if options.start_seconds < 0:
        raise AudioError("Render start cannot be negative")
    rate = options.sample_rate
    playing = audible(tracks)

    keys = sidechain_keys(playing, tracks, rate, tail_seconds=options.tail_seconds, loader=loader)

    prepared: list[tuple[int, AudioBuffer]] = []
    end = 0
    for track in playing:
        audio = prepare_track(
            track, rate, tail_seconds=options.tail_seconds, keys=keys, loader=loader
        )
        offset = round(track.start_offset_seconds * rate)
        prepared.append((offset, audio))
        end = max(end, offset + audio.shape[1])

    start = round(options.start_seconds * rate)
    if options.duration_seconds is not None:
        stop = start + round(options.duration_seconds * rate)
    else:
        if not playing:
            raise AudioError("Nothing to render: every track is muted or the session is empty")
        stop = end
    if stop <= start:
        raise AudioError("The render window is empty")

    total = np.zeros((2, stop), dtype=np.float64)
    known = {bus.id for bus in buses}
    # Only buses that sound and are fed get a buffer.
    inputs: dict[str, np.ndarray] = {}
    sounding = {bus.id for bus in buses if not bus.mute}
    for track, (offset, audio) in zip(playing, prepared, strict=True):
        feeds = [(send.bus, 10 ** (send.level_db / 20)) for send in track.sends]
        if track.output_bus in known:
            feeds.append((str(track.output_bus), 1.0))
        else:
            _add(total, audio, offset)
        for bus_id, gain in feeds:
            if bus_id in sounding:
                if bus_id not in inputs:
                    inputs[bus_id] = np.zeros((2, stop), dtype=np.float64)
                _add(inputs[bus_id], audio, offset, gain)
    del prepared
    for bus in buses:
        if bus.id in inputs:
            summed = apply_chain(bus.effects, inputs.pop(bus.id).astype(np.float32), rate)
            _add(total, dsp.to_channels(dsp.apply_gain(summed, bus.gain_db), 2), 0)

    mixed = dsp.apply_gain(total.astype(np.float32), master.gain_db)
    mixed = apply_chain(master.effects, mixed, rate)
    mixed = dsp.to_channels(mixed, 2)[:, start:stop]
    return np.ascontiguousarray(dsp.to_channels(mixed, options.channels))
