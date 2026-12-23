"""Time-based creative effects written in NumPy and SciPy: delay and chorus."""

import math

import numpy as np
from scipy import signal

from app.audio.types import AudioBuffer, FloatArray, as_buffer

_CHUNK = 1 << 17
# A mono source that becomes stereo keeps its loudness: the same -3 dB per side as dsp.pan.
_MONO_TO_SIDE = math.sqrt(0.5)


def _to_stereo(audio: AudioBuffer) -> FloatArray:
    if audio.shape[0] == 1:
        return np.repeat(audio.astype(np.float64) * _MONO_TO_SIDE, 2, axis=0)
    return audio.astype(np.float64)


def delay(
    audio: AudioBuffer,
    sample_rate: int,
    *,
    time_ms: float,
    feedback: float,
    wet_level: float,
    low_cut_hz: float,
    high_cut_hz: float,
    ping_pong: bool,
) -> AudioBuffer:
    """Echoes that repeat every ``time_ms``, each one ``feedback`` times the one before.

    The filters sit in the feedback path, so repeats get darker and thinner as they fade.
    The dry signal is not changed. ``ping_pong`` starts left and alternates sides, which
    makes a mono source stereo. Echoes stop at the end of the buffer: the mixer adds the
    render tail before the chain.
    """
    dry = _to_stereo(audio) if ping_pong and audio.shape[0] <= 2 else audio.astype(np.float64)
    channels, frames = dry.shape
    step = max(1, round(time_ms / 1000.0 * sample_rate))
    if wet_level == 0 or step >= frames:
        return as_buffer(dry)
    nyquist = sample_rate / 2.0
    sos = signal.butter(1, low_cut_hz, btype="highpass", fs=sample_rate, output="sos")
    if high_cut_hz < nyquist * 0.95:
        cut = signal.butter(1, high_cut_hz, btype="lowpass", fs=sample_rate, output="sos")
        sos = np.concatenate([sos, cut])
    state = np.zeros((sos.shape[0], channels, 2))
    wet = np.zeros_like(dry)
    crossed = ping_pong and channels == 2
    # The first echo is on the left only; from there each repeat changes side.
    left = dry.mean(axis=0) * math.sqrt(2.0) if crossed else None
    source = dry if left is None else np.stack([left, np.zeros(frames)])
    # Each chunk is one delay long, so it only needs echoes that are already finished.
    for start in range(step, frames, step):
        stop = min(frames, start + step)
        past = slice(start - step, stop - step)
        echo = wet[::-1, past] if crossed else wet[:, past]
        wet[:, start:stop], state = signal.sosfilt(
            sos, source[:, past] + feedback * echo, axis=-1, zi=state
        )
    return as_buffer(dry + wet_level * wet)


def _read(samples: FloatArray, position: FloatArray) -> FloatArray:
    """Samples at fractional positions, with 4-point Hermite interpolation."""
    base = np.floor(position).astype(np.int64)
    t = position - base
    last = len(samples) - 1

    def at(offset: int) -> FloatArray:
        index = base + offset
        inside = (index >= 0) & (index <= last)
        return np.where(inside, samples[np.clip(index, 0, last)], 0.0)

    a, b, c, d = at(-1), at(0), at(1), at(2)
    slope_b, slope_c = (c - a) / 2.0, (d - b) / 2.0
    cubic = 2.0 * (b - c) + slope_b + slope_c
    square = -3.0 * (b - c) - 2.0 * slope_b - slope_c
    out: FloatArray = ((cubic * t + square) * t + slope_b) * t + b
    return out


def chorus(
    audio: AudioBuffer,
    sample_rate: int,
    *,
    rate_hz: float,
    depth_ms: float,
    delay_ms: float,
    mix: float,
    width: float,
) -> AudioBuffer:
    """Blend in a copy whose short delay drifts, which thickens the sound.

    ``width`` shifts the drift between left and right by up to half a cycle; above 0 it
    makes a mono source stereo. The drift starts at time zero, so renders repeat exactly.
    """
    if mix == 0 or audio.shape[1] == 0:
        return audio
    dry = _to_stereo(audio) if width > 0 and audio.shape[0] == 1 else audio.astype(np.float64)
    out = np.empty(dry.shape, dtype=np.float32)
    frames = dry.shape[1]
    # The delay never gets negative: the copy cannot run ahead of the source.
    swing = min(depth_ms, delay_ms) / 1000.0 * sample_rate
    center = delay_ms / 1000.0 * sample_rate
    for channel in range(dry.shape[0]):
        phase = math.pi * width * (channel % 2)
        for start in range(0, frames, _CHUNK):
            stop = min(frames, start + _CHUNK)
            n = np.arange(start, stop, dtype=np.float64)
            drift = np.sin(2.0 * math.pi * rate_hz * n / sample_rate + phase)
            wet = _read(dry[channel], n - center - swing * drift)
            out[channel, start:stop] = dry[channel, start:stop] * (1.0 - mix) + wet * mix
    return out
