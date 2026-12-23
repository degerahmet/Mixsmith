"""Conversions shared by the project readers."""

import math
from bisect import bisect_right
from dataclasses import dataclass

MIN_DB = -96.0
MAX_DB = 24.0


def gain_to_db(gain: float) -> float:
    """A linear gain as dB, kept inside the range of a Mixsmith fader."""
    if not math.isfinite(gain) or abs(gain) < 1e-9:
        return MIN_DB
    return clamp(20 * math.log10(abs(gain)), MIN_DB, MAX_DB)


def clamp(value: float, low: float, high: float) -> float:
    return min(high, max(low, value))


def number(text: str | None, default: float = 0.0) -> float:
    """A finite number from project text, or the default."""
    try:
        value = float(text) if text is not None else default
    except ValueError:
        return default
    return value if math.isfinite(value) else default


@dataclass(frozen=True)
class TempoPoint:
    beat: float
    bpm: float
    # True when the tempo glides from here to the next point.
    ramp: bool = False


class TempoMap:
    """Beats to seconds, with tempo changes."""

    def __init__(self, points: list[TempoPoint], default: float = 120.0) -> None:
        ordered = sorted((p for p in points if 1 <= p.bpm <= 2_000), key=lambda p: p.beat)
        if not ordered:
            ordered = [TempoPoint(0.0, default)]
        if ordered[0].beat > 0:
            ordered.insert(0, TempoPoint(0.0, ordered[0].bpm))
        elif ordered[0].beat < 0:
            # Only what applies from the start of the timeline matters.
            before = [p for p in ordered if p.beat <= 0]
            ordered = [TempoPoint(0.0, before[-1].bpm, before[-1].ramp), *ordered[len(before) :]]
        self.points = ordered
        self._beats = [p.beat for p in ordered]
        self._seconds = [0.0]
        for index in range(1, len(ordered)):
            self._seconds.append(self._seconds[-1] + self._span(index - 1, ordered[index].beat))

    def _span(self, index: int, beat: float) -> float:
        """Seconds from point ``index`` to ``beat``, which is before the next point."""
        point = self.points[index]
        length = beat - point.beat
        following = self.points[index + 1] if index + 1 < len(self.points) else None
        if not point.ramp or following is None or following.beat <= point.beat:
            return 60 * length / point.bpm
        slope = (following.bpm - point.bpm) / (following.beat - point.beat)
        if abs(slope) < 1e-9:
            return 60 * length / point.bpm
        return 60 / slope * math.log((point.bpm + slope * length) / point.bpm)

    def seconds(self, beat: float) -> float:
        if beat <= 0:
            return 60 * beat / self.points[0].bpm
        index = bisect_right(self._beats, beat) - 1
        return self._seconds[index] + self._span(index, beat)

    @property
    def changes(self) -> bool:
        return len({round(p.bpm, 4) for p in self.points}) > 1
