"""Level-dependent processing written in NumPy and SciPy: de-esser, gate,
multiband compressor, and sidechain.

Detectors work on short blocks instead of single samples, which keeps the state machines
in Python fast enough for whole songs; the gain is interpolated between blocks, so it has
no steps. One gain is applied to every channel, so the stereo image does not move.
"""

import math
from dataclasses import dataclass

import numpy as np
from scipy import signal

from app.audio.types import AudioBuffer, FloatArray, as_buffer, db_to_gain

BLOCK = 32
_FLOOR = 1e-9
# Half a cycle of 40 Hz.
_DETECTOR_MS = 12.5


def block_peaks(audio: AudioBuffer | FloatArray) -> FloatArray:
    """Highest absolute level across channels in each block of ``BLOCK`` frames."""
    frames = audio.shape[1]
    blocks = -(-frames // BLOCK)
    padded = np.zeros(blocks * BLOCK, dtype=np.float64)
    padded[:frames] = np.abs(audio).max(axis=0)
    return padded.reshape(blocks, BLOCK).max(axis=1)


def smoothing(milliseconds: float, sample_rate: int) -> float:
    """Per-block coefficient of an exponential with this time constant."""
    return math.exp(-BLOCK / max(1e-9, milliseconds / 1000.0 * sample_rate))


def follow(
    target_db: FloatArray, sample_rate: int, attack_ms: float, release_ms: float
) -> FloatArray:
    """Smooth a gain in dB: ``attack_ms`` while it falls, ``release_ms`` while it recovers."""
    down, up = smoothing(attack_ms, sample_rate), smoothing(release_ms, sample_rate)
    out = np.empty_like(target_db)
    gain = 0.0
    for index, target in enumerate(target_db.tolist()):
        keep = down if target < gain else up
        gain = target + (gain - target) * keep
        out[index] = gain
    return out


def spread(gain_db: FloatArray, frames: int) -> FloatArray:
    """Per-frame linear gain from per-block gains in dB."""
    centers = np.arange(len(gain_db)) * BLOCK + (BLOCK - 1) / 2.0
    return np.power(10.0, np.interp(np.arange(frames), centers, gain_db) / 20.0)


def deess(
    audio: AudioBuffer,
    sample_rate: int,
    *,
    frequency_hz: float,
    threshold_db: float,
    ratio: float,
    max_reduction_db: float,
    attack_ms: float,
    release_ms: float,
) -> AudioBuffer:
    """Turn down the band above ``frequency_hz`` only while it is louder than the threshold.

    The band is split off with a zero-phase filter and the rest is what remains, so the
    two add up to the original exactly: below the threshold nothing changes.
    """
    frames = audio.shape[1]
    corner = min(frequency_hz, sample_rate / 2.0 * 0.9)
    sos = signal.butter(2, corner, btype="highpass", fs=sample_rate, output="sos")
    if frames <= 16:
        return audio
    band = signal.sosfiltfilt(sos, audio.astype(np.float64), axis=-1)
    wanted = np.maximum(reduction(block_peaks(band), threshold_db, ratio), -max_reduction_db)
    if not wanted.any():
        return audio
    gain = spread(follow(wanted, sample_rate, attack_ms, release_ms), frames)
    return as_buffer(audio + band * (gain - 1.0))


def gate(
    audio: AudioBuffer,
    sample_rate: int,
    *,
    threshold_db: float,
    hysteresis_db: float,
    reduction_db: float,
    attack_ms: float,
    hold_ms: float,
    release_ms: float,
) -> AudioBuffer:
    """Turn the signal down by ``reduction_db`` while it is quieter than the threshold.

    It opens at the threshold and closes ``hysteresis_db`` below it after ``hold_ms``, so
    a level near the threshold does not make it chatter. Rendering is offline, so it opens
    ahead of the sound by the attack time and does not cut into the hit.
    """
    frames = audio.shape[1]
    if frames == 0 or reduction_db == 0:
        return audio
    peaks = held_peaks(audio, sample_rate)
    opens = peaks >= db_to_gain(threshold_db)
    stays = peaks >= db_to_gain(threshold_db - hysteresis_db)
    hold = round(hold_ms / 1000.0 * sample_rate / BLOCK)
    is_open = np.zeros(len(peaks), dtype=bool)
    state, left = False, 0
    for index, (start, stay) in enumerate(zip(opens.tolist(), stays.tolist(), strict=True)):
        if start or (state and stay):
            state, left = True, hold
        elif state:
            left -= 1
            state = left >= 0
        is_open[index] = state
    # The gain is interpolated between blocks: open one block early to be open on the hit.
    is_open[:-1] |= is_open[1:].copy()
    # Linear ramp in dB over the attack, finished when the sound arrives.
    ahead = max(1, round(attack_ms / 1000.0 * sample_rate / BLOCK))
    up_step = reduction_db / ahead
    release = smoothing(release_ms, sample_rate)
    closed = -reduction_db
    falling = np.empty(len(peaks), dtype=np.float64)
    level = closed
    for index, opened in enumerate(is_open.tolist()):
        level = 0.0 if opened else closed + (level - closed) * release
        falling[index] = level
    gain_db = falling
    level = closed
    for index in range(len(peaks) - 1, -1, -1):
        level = 0.0 if is_open[index] else max(closed, level - up_step)
        gain_db[index] = max(falling[index], level)
    return as_buffer(audio * spread(gain_db, frames))


def held_peaks(audio: AudioBuffer | FloatArray, sample_rate: int) -> FloatArray:
    """Block peaks that look back over half a cycle of a low note, which crosses zero for
    longer than one block."""
    look_back = max(1, round(_DETECTOR_MS / 1000.0 * sample_rate / BLOCK))
    peaks = np.concatenate([np.zeros(look_back - 1), block_peaks(audio)])
    held: FloatArray = np.lib.stride_tricks.sliding_window_view(peaks, look_back).max(axis=1)
    return held


def reduction(peaks: FloatArray, threshold_db: float, ratio: float) -> FloatArray:
    """The gain in dB, 0 or less, that a compressor wants for each block."""
    level_db = 20.0 * np.log10(np.maximum(peaks, _FLOOR))
    wanted: FloatArray = -np.maximum(0.0, level_db - threshold_db) * (1.0 - 1.0 / ratio)
    return wanted


@dataclass(frozen=True)
class Band:
    threshold_db: float
    ratio: float
    gain_db: float


def multiband(
    audio: AudioBuffer,
    sample_rate: int,
    *,
    low: Band,
    mid: Band,
    high: Band,
    low_crossover_hz: float,
    high_crossover_hz: float,
    attack_ms: float,
    release_ms: float,
) -> AudioBuffer:
    """Compress lows, mids, and highs separately, with a level control for each.

    The low and high bands come from zero-phase filters and the mids are what remains, so
    the bands always add up to the original and nothing changes until a band is turned
    down or its gain is moved.
    """
    frames = audio.shape[1]
    top = sample_rate / 2.0 * 0.9
    if frames <= 16:
        return audio

    def split(kind: str, hz: float) -> AudioBuffer:
        sos = signal.butter(2, min(hz, top), btype=kind, fs=sample_rate, output="sos")
        return np.stack(
            [signal.sosfiltfilt(sos, side.astype(np.float64)).astype(np.float32) for side in audio]
        )

    lows, highs = split("lowpass", low_crossover_hz), split("highpass", high_crossover_hz)
    out = audio.astype(np.float32, copy=True)
    for settings, band in ((low, lows), (high, highs), (mid, audio - lows - highs)):
        wanted = reduction(held_peaks(band, sample_rate), settings.threshold_db, settings.ratio)
        if settings.gain_db == 0 and not wanted.any():
            continue
        gain = spread(follow(wanted, sample_rate, attack_ms, release_ms) + settings.gain_db, frames)
        out += band * (gain - 1.0).astype(np.float32)
    return out


@dataclass(frozen=True)
class SidechainKey:
    """The level of the track that triggers a sidechain, on that track's own time."""

    peaks: FloatArray
    # Where the track starts on the timeline, in frames.
    offset: int


def sidechain(
    audio: AudioBuffer,
    sample_rate: int,
    key: SidechainKey,
    *,
    offset: int,
    threshold_db: float,
    ratio: float,
    max_reduction_db: float,
    attack_ms: float,
    release_ms: float,
) -> AudioBuffer:
    """Turn ``audio`` down while another track, the key, is louder than the threshold.

    ``offset`` is where ``audio`` starts on the timeline in frames, so the two stay in
    time wherever the files begin.
    """
    wanted = np.maximum(reduction(key.peaks, threshold_db, ratio), -max_reduction_db)
    if not wanted.any():
        return audio
    # Room for the gain to recover after the key track has ended.
    rest = math.ceil(8.0 * release_ms / 1000.0 * sample_rate / BLOCK)
    gain_db = follow(np.concatenate([wanted, np.zeros(rest)]), sample_rate, attack_ms, release_ms)
    centers = np.arange(len(gain_db)) * BLOCK + (BLOCK - 1) / 2.0
    positions = np.arange(audio.shape[1]) + (offset - key.offset)
    per_frame = np.interp(positions, centers, gain_db, left=0.0, right=0.0)
    return as_buffer(audio * np.power(10.0, per_frame / 20.0))
