"""Level automation: parts of the timeline where a track is louder or softer.

A track has a list of level changes, each for one stretch of time, such as a chorus. They
add to the fader, after the effect chain and before pan and sends, so they do not change how
hard a compressor works. Between two levels the gain moves in a straight line in dB, centered
on the boundary, so nothing clicks.

Times are on the session's timeline: moving a clip does not move its automation, just as it
does not move the sections.
"""

from collections.abc import Iterable, Sequence
from itertools import pairwise
from typing import Any

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from app.audio.types import AudioBuffer

MAX_CHANGES = 200
MIN_SECONDS = 0.05
DEFAULT_FADE_SECONDS = 0.05
_CHUNK = 1 << 16
# Times closer than this are the same place.
_SAME = 0.001


class LevelChange(BaseModel):
    """One stretch of the timeline with its own level."""

    model_config = ConfigDict(extra="forbid")

    start_seconds: float = Field(ge=0.0, le=36_000.0)
    end_seconds: float = Field(gt=0.0, le=36_000.0)
    gain_db: float = Field(ge=-60.0, le=12.0, description="Added to the fader, in dB")
    fade_seconds: float = Field(
        default=DEFAULT_FADE_SECONDS,
        ge=0.005,
        le=10.0,
        description="How long the change takes at the start and the end",
    )

    @model_validator(mode="after")
    def long_enough(self) -> "LevelChange":
        if self.end_seconds - self.start_seconds < MIN_SECONDS - 1e-9:
            raise ValueError(f"A level change lasts at least {MIN_SECONDS} s")
        return self


def check_order(changes: Sequence[LevelChange]) -> None:
    for before, after in pairwise(changes):
        if after.start_seconds < before.end_seconds - 1e-9:
            raise ValueError("Level changes must be in time order and cannot overlap")


_CHANGES: TypeAdapter[list[LevelChange]] = TypeAdapter(list[LevelChange])


def parse_automation(data: Any) -> list[LevelChange]:
    changes = _CHANGES.validate_python(data or [])
    check_order(changes)
    return changes


def dump_automation(changes: Iterable[LevelChange]) -> list[dict[str, Any]]:
    return [change.model_dump(mode="json") for change in changes]


def set_level(changes: Sequence[LevelChange], new: LevelChange) -> list[LevelChange]:
    """``changes`` with ``new`` in place of whatever was there; 0 dB clears that stretch."""
    out: list[LevelChange] = [] if abs(new.gain_db) < 1e-9 else [new]
    for old in changes:
        for start, end in (
            (old.start_seconds, min(old.end_seconds, new.start_seconds)),
            (max(old.start_seconds, new.end_seconds), old.end_seconds),
        ):
            if end - start >= MIN_SECONDS:
                out.append(old.model_copy(update={"start_seconds": start, "end_seconds": end}))
    return sorted(out, key=lambda change: change.start_seconds)


def curve_points(changes: Sequence[LevelChange]) -> list[tuple[float, float]]:
    """The level over time as ``(seconds, dB)`` corners, with straight lines between them.

    Before the first corner and after the last one the level stays the same. Empty when
    nothing changes the level.
    """
    if not changes:
        return []
    # Steps of the level: (from here on, dB, fade into it).
    steps: list[tuple[float, float, float]] = []
    previous_end = 0.0
    fade_out = DEFAULT_FADE_SECONDS
    for change in changes:
        if change.start_seconds - previous_end > _SAME:
            steps.append((previous_end, 0.0, fade_out))
        steps.append((change.start_seconds, change.gain_db, change.fade_seconds))
        previous_end, fade_out = change.end_seconds, change.fade_seconds
    steps.append((previous_end, 0.0, fade_out))

    points = [(0.0, steps[0][1])]
    for index in range(1, len(steps)):
        at, level, fade = steps[index]
        before = steps[index - 1]
        # A fade takes at most the length of its shorter neighbor, so fades never meet.
        room = [at - before[0]]
        if index + 1 < len(steps):
            room.append(steps[index + 1][0] - at)
        half = min(fade, *room) / 2
        points += [(at - half, before[1]), (at + half, level)]
    return [(round(seconds, 6), level) for seconds, level in points]


def apply_automation(
    audio: AudioBuffer, changes: Sequence[LevelChange], sample_rate: int, offset: int
) -> AudioBuffer:
    """Apply the level curve to audio whose first sample is at ``offset`` on the timeline."""
    points = curve_points(changes)
    if not points:
        return audio
    at = np.array([seconds for seconds, _ in points]) * sample_rate
    levels = np.array([level for _, level in points])
    out = np.empty_like(audio)
    # In chunks: a curve as long as the song in float64 would cost more than the audio.
    for start in range(0, audio.shape[1], _CHUNK):
        part = audio[:, start : start + _CHUNK]
        frames = np.arange(start, start + part.shape[1]) + offset
        gain = 10 ** (np.interp(frames, at, levels) / 20)
        out[:, start : start + _CHUNK] = part * gain.astype(np.float32)
    return out
