"""Tempo, key, and sections of a song, estimated from its sound.

These are estimates, not measurements like loudness: tempo can be off by a factor of two,
relative keys share the same notes, and a section boundary is a place where the sound
changes, not proof of a verse or a chorus. So every estimate has a confidence, sections get
neutral letters (the same letter for parts that sound alike), and what cannot be told is
``None`` instead of a guess.

Works on one mono signal at ``RATE``. Only NumPy and SciPy, and always the same result for
the same audio.
"""

import itertools
from collections.abc import Sequence

import numpy as np
from pydantic import BaseModel, ConfigDict, Field
from scipy import ndimage, signal

from app.audio.types import FloatArray

RATE = 22_050
STRUCTURE_VERSION = 1
MIN_SECONDS = 8.0
SILENCE_DBFS = -60.0

_HOP = 256
_WINDOW = 1024
_SECTION_HOP = 512
_BPM_RANGE = (50.0, 200.0)
_MIN_TEMPO_CONFIDENCE = 0.15
_MIN_ONSET_DB = 0.5
# Share of the song in which notes stand out. Below it (drums, noise) there is no key.
_MIN_TONAL_SHARE = 0.4

NOTES = ("C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")
# Temperley's key profiles: how often each scale step is heard in a major or minor key.
_MAJOR = np.array([0.748, 0.06, 0.488, 0.082, 0.67, 0.46, 0.096, 0.715, 0.104, 0.366, 0.057, 0.4])
_MINOR = np.array(
    [0.712, 0.084, 0.474, 0.618, 0.049, 0.46, 0.105, 0.747, 0.404, 0.067, 0.133, 0.33]
)


class Tempo(BaseModel):
    bpm: float
    confidence: float = Field(ge=0.0, le=1.0, description="How regular the pulse is, 0 to 1")
    # Half or double time, when it fits nearly as well.
    alternatives: list[float]


class Key(BaseModel):
    name: str = Field(description="Such as 'A minor'")
    confidence: float = Field(ge=0.0, le=1.0, description="Lead over the next best key, 0 to 1")
    alternatives: list[str]


class Section(BaseModel):
    start_seconds: float
    end_seconds: float
    # A letter; parts that sound alike share it.
    label: str
    # Level of the section against the whole song.
    level_db: float


class NamedSection(BaseModel):
    """A section as the user and the assistant refer to it."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=60)
    start_seconds: float = Field(ge=0.0)
    end_seconds: float = Field(gt=0.0)


class SongStructure(BaseModel):
    version: int = STRUCTURE_VERSION
    duration_seconds: float
    tempo: Tempo | None
    key: Key | None
    sections: list[Section]


def analyze(mono: FloatArray) -> SongStructure:
    """Estimate everything for one mono signal at ``RATE``."""
    duration = mono.size / RATE
    level = 10 * np.log10(np.mean(np.square(mono)) + 1e-20) if mono.size else -200.0
    if duration < MIN_SECONDS or level < SILENCE_DBFS:
        return SongStructure(duration_seconds=duration, tempo=None, key=None, sections=[])
    tempo = estimate_tempo(mono)
    return SongStructure(
        duration_seconds=round(duration, 3),
        tempo=tempo,
        key=estimate_key(mono),
        sections=find_sections(mono),
    )


def name_sections(sections: Sequence[Section]) -> list[NamedSection]:
    """Unique names from the letters: A, B, A 2, B 2."""
    seen: dict[str, int] = {}
    named = []
    for section in sections:
        seen[section.label] = seen.get(section.label, 0) + 1
        count = seen[section.label]
        named.append(
            NamedSection(
                name=section.label if count == 1 else f"{section.label} {count}",
                start_seconds=section.start_seconds,
                end_seconds=section.end_seconds,
            )
        )
    return named


# Tempo


def _band_matrix(bins: int, bands: int) -> FloatArray:
    """Sums FFT bins into bands that are even in pitch above 500 Hz and in Hz below."""
    nyquist = RATE / 2
    mel = np.linspace(0, 2595 * np.log10(1 + nyquist / 700), bands + 1)
    edges = np.round(700 * (10 ** (mel / 2595) - 1) / nyquist * (bins - 1)).astype(int)
    matrix = np.zeros((bands, bins))
    for band in range(bands):
        low = edges[band]
        matrix[band, low : max(low + 1, edges[band + 1])] = 1.0
    return matrix


def _log_bands(mono: FloatArray, window: int, hop: int, bands: int) -> FloatArray:
    """Band levels in dB, shaped ``(bands, frames)``, at most 60 dB below the loudest."""
    _, _, spectrum = signal.stft(
        mono, RATE, nperseg=window, noverlap=window - hop, padded=False, boundary=None
    )
    power = _band_matrix(spectrum.shape[0], bands) @ np.square(np.abs(spectrum))
    db = 10 * np.log10(power + 1e-20)
    return np.asarray(np.maximum(db, db.max() - 60.0))


def onset_envelope(mono: FloatArray) -> FloatArray:
    """How much new energy starts at each moment, ``RATE / _HOP`` values a second."""
    levels = _log_bands(mono, _WINDOW, _HOP, 32)
    rise = np.maximum(levels[:, 1:] - levels[:, :-1], 0.0).mean(axis=0)
    # Slow swells are not onsets.
    local = ndimage.uniform_filter1d(rise, size=round(1.0 * RATE / _HOP))
    return np.asarray(np.maximum(rise - local, 0.0))


def estimate_tempo(mono: FloatArray) -> Tempo | None:
    envelope = onset_envelope(mono)
    # A held note has no onsets, only rounding noise that can look regular.
    if envelope.max(initial=0.0) < _MIN_ONSET_DB:
        return None
    fps = RATE / _HOP
    envelope = envelope - envelope.mean()
    energy = float(envelope @ envelope)
    if energy <= 1e-9:
        return None
    correlation = signal.correlate(envelope, envelope, method="fft")[envelope.size - 1 :]
    # Longer lags overlap less, so they are scaled up to be comparable.
    lags = np.arange(correlation.size)
    correlation = correlation / energy * envelope.size / np.maximum(envelope.size - lags, 1)
    # A steady pulse also repeats after 2, 3, ... beats. Using many of them makes the
    # estimate far finer than one frame.
    candidates = np.arange(*_BPM_RANGE, 0.05)
    period = 60.0 * fps / candidates
    longest = envelope.size * 0.5
    beats = np.arange(1, 17)
    positions = period[:, None] * beats[None, :]
    usable = positions < longest
    values = np.interp(positions.ravel(), lags, correlation).reshape(positions.shape)
    score = np.where(usable, values, 0).sum(axis=1) / np.maximum(usable.sum(axis=1), 1)
    # Beats are usually split in two. One and a half beats also repeat, but their half does
    # not, which is what tells 140 BPM from 93.
    halves = np.interp((period[:, None] * (beats[None, :8] - 0.5)).ravel(), lags, correlation)
    split = np.maximum(halves.reshape(candidates.size, 8).mean(axis=1), 0.0)
    # Among multiples of the same pulse, people tap along near 110 BPM.
    prior = np.exp(-0.5 * np.square(np.log2(candidates / 110.0) / 0.9))
    weighted = (score + 0.5 * split) * prior
    best = int(np.argmax(weighted))
    confidence = float(np.clip(score[best], 0.0, 1.0))
    if confidence < _MIN_TEMPO_CONFIDENCE:
        return None
    alternatives = []
    for factor in (0.5, 2.0):
        other = candidates[best] * factor
        if _BPM_RANGE[0] <= other < _BPM_RANGE[1]:
            near = np.abs(candidates - other) <= 1.0
            if weighted[near].max() > 0.5 * weighted[best]:
                alternatives.append(round(float(other), 1))
    return Tempo(
        bpm=round(float(candidates[best]), 1),
        confidence=round(confidence, 2),
        alternatives=alternatives,
    )


# Key


def pitch_classes(mono: FloatArray) -> FloatArray:
    """Strength of the 12 notes over time, shaped ``(12, frames)``, about 5 frames a second."""
    window, hop = 8192, 4096
    freqs, _, spectrum = signal.stft(
        mono, RATE, nperseg=window, noverlap=window - hop, padded=False, boundary=None
    )
    magnitude = np.abs(spectrum)
    # Only peaks: a drum hit fills every bin, a note stands out from its neighbours.
    peaks = (magnitude > ndimage.median_filter(magnitude, size=(17, 1)) * 4) & (
        magnitude == ndimage.maximum_filter1d(magnitude, size=3, axis=0)
    )
    usable = (freqs >= 55.0) & (freqs <= 2_000.0)
    magnitude = np.where(peaks, magnitude, 0.0)[usable]
    midi = 69 + 12 * np.log2(freqs[usable] / 440.0)
    classes = np.round(midi).astype(int) % 12
    out = np.zeros((12, magnitude.shape[1]))
    for note in range(12):
        # The square root keeps one loud note from hiding the chord around it.
        out[note] = np.sqrt(magnitude[classes == note]).sum(axis=0)
    return out


def estimate_key(mono: FloatArray) -> Key | None:
    chroma = pitch_classes(mono)
    total = chroma.sum(axis=1)
    if (chroma > 0).any(axis=0).mean() < _MIN_TONAL_SHARE or np.std(total) < 1e-9:
        return None
    scores = []
    relative = {}
    for tonic in range(12):
        for mode, profile in (("major", _MAJOR), ("minor", _MINOR)):
            fit = float(np.corrcoef(total, np.roll(profile, tonic))[0, 1])
            name = f"{NOTES[tonic]} {mode}"
            scores.append((fit, name))
            other = (tonic + 9) % 12 if mode == "major" else (tonic + 3) % 12
            relative[name] = f"{NOTES[other]} {'minor' if mode == 'major' else 'major'}"
    scores.sort(key=lambda item: -item[0])
    best = scores[0][0]
    confidence = float(np.clip((best - scores[1][0]) / max(best, 1e-9), 0.0, 1.0))
    if best < 0.5:
        return None
    # The relative key has the same notes, so numbers alone never rule it out.
    close = [relative[scores[0][1]]]
    close += [n for fit, n in scores[1:4] if best - fit < 0.1 and n not in close]
    return Key(name=scores[0][1], confidence=round(confidence, 2), alternatives=close)


# Sections


def find_sections(mono: FloatArray, *, min_seconds: float = 8.0) -> list[Section]:
    """Split the song where its sound changes and stays changed."""
    step = 0.5
    duration = mono.size / RATE
    levels = _log_bands(mono, 2 * _SECTION_HOP, _SECTION_HOP, 20)
    features = _section_features(levels, step)
    count = features.shape[1]
    starts = [0.0]
    kernel = round(min_seconds / step)
    if count >= 2 * kernel:
        novelty = _novelty(features, kernel)
        peaks, _ = signal.find_peaks(
            novelty, height=0.25, prominence=0.12, distance=max(1, round(min_seconds / step))
        )
        for peak in peaks:
            at = _refine(levels, peak * step)
            if at - starts[-1] >= min_seconds * 0.6 and duration - at >= min_seconds * 0.6:
                starts.append(at)
    ends = [*starts[1:], duration]
    labels = _label(
        features, [(round(a / step), round(b / step)) for a, b in zip(starts, ends, strict=True)]
    )
    whole = np.mean(np.square(mono)) + 1e-20
    return [
        Section(
            start_seconds=round(start, 3),
            end_seconds=round(end, 3),
            label=label,
            level_db=round(
                float(
                    10
                    * np.log10(
                        (np.mean(np.square(mono[round(start * RATE) : round(end * RATE)])) + 1e-20)
                        / whole
                    )
                ),
                1,
            ),
        )
        for start, end, label in zip(starts, ends, labels, strict=True)
    ]


def _section_features(levels: FloatArray, step: float) -> FloatArray:
    """Timbre and level, averaged over ``step`` seconds, shaped ``(features, blocks)``."""
    fps = RATE / _SECTION_HOP
    blocks = max(1, int(levels.shape[1] / (fps * step)))
    edges = np.linspace(0, levels.shape[1], blocks + 1).round().astype(int)
    out = np.stack(
        [levels[:, a : max(a + 1, b)].mean(axis=1) for a, b in itertools.pairwise(edges)],
        axis=1,
    )
    # In units of 10 dB: a section differs when bands move by several dB.
    return np.asarray((out - out.mean(axis=1, keepdims=True)) / 10.0)


def _novelty(features: FloatArray, kernel: int) -> FloatArray:
    """At each block, how different the sound after it is from the sound before it, compared
    with how much it varies on each side. 0 is no change."""
    count = features.shape[1]
    out = np.zeros(count)
    for at in range(kernel // 2, count - kernel // 2):
        before = features[:, max(0, at - kernel) : at]
        after = features[:, at : at + kernel]
        jump = np.sqrt(np.mean(np.square(before.mean(axis=1) - after.mean(axis=1))))
        spread = np.sqrt((before.var(axis=1).mean() + after.var(axis=1).mean()) / 2)
        out[at] = jump / (0.35 + spread)
    return out


def _refine(levels: FloatArray, at: float) -> float:
    """Find the moment near ``at`` that divides the sound best, to about 25 ms."""
    fps = RATE / _SECTION_HOP
    span, reach = round(4.0 * fps), round(1.5 * fps)
    sums = np.concatenate([np.zeros((levels.shape[0], 1)), np.cumsum(levels, axis=1)], axis=1)
    centre = round(at * fps)
    places = np.arange(max(span, centre - reach), min(levels.shape[1] - span, centre + reach))
    if places.size == 0:
        return at
    before = (sums[:, places] - sums[:, places - span]) / span
    after = (sums[:, places + span] - sums[:, places]) / span
    return float(places[int(np.argmax(np.square(after - before).sum(axis=0)))] / fps)


def _label(features: FloatArray, spans: Sequence[tuple[int, int]]) -> list[str]:
    """The same letter for sections with a similar average sound."""
    known: list[FloatArray] = []
    labels = []
    for a, b in spans:
        mean = features[:, a : max(a + 1, b)].mean(axis=1)
        distances = [float(np.sqrt(np.mean(np.square(mean - other)))) for other in known]
        if distances and min(distances) < 0.25:
            index = int(np.argmin(distances))
        else:
            index = len(known)
            known.append(mean)
        labels.append(chr(ord("A") + min(index, 25)))
    return labels
