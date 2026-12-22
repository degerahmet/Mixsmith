"""Waveform overviews: the lowest and highest sample in each time bucket, per channel."""

import numpy as np
from pydantic import BaseModel

from app.audio.types import AudioBuffer

DEFAULT_BUCKETS = 4096


class WaveformPeaks(BaseModel):
    sample_rate: int
    frames: int
    channels: int
    buckets: int
    # [channel][bucket], linear amplitude in -1..1 (more for floating-point overs).
    min: list[list[float]]
    max: list[list[float]]


def _round(values: np.ndarray) -> list[float]:
    # Four decimals is well below a pixel on any display and keeps the JSON small.
    return [round(float(v), 4) for v in values]


def peaks(audio: AudioBuffer, sample_rate: int, buckets: int = DEFAULT_BUCKETS) -> WaveformPeaks:
    """Split the audio into ``buckets`` equal slices (fewer for very short audio)."""
    frames = audio.shape[1]
    count = max(1, min(buckets, frames))
    edges = np.linspace(0, frames, count + 1).astype(np.int64)
    starts = edges[:-1]
    lows = np.minimum.reduceat(audio, starts, axis=1) if frames else np.zeros((audio.shape[0], 1))
    highs = np.maximum.reduceat(audio, starts, axis=1) if frames else np.zeros((audio.shape[0], 1))
    return WaveformPeaks(
        sample_rate=sample_rate,
        frames=frames,
        channels=audio.shape[0],
        buckets=count,
        min=[_round(row) for row in lows],
        max=[_round(row) for row in highs],
    )


def downsample(waveform: WaveformPeaks, buckets: int) -> WaveformPeaks:
    """Merge buckets for a narrower display. Exact: a merged bucket keeps the extremes."""
    if buckets >= waveform.buckets:
        return waveform
    starts = np.linspace(0, waveform.buckets, buckets + 1).astype(np.int64)[:-1]
    lows = np.minimum.reduceat(np.asarray(waveform.min), starts, axis=1)
    highs = np.maximum.reduceat(np.asarray(waveform.max), starts, axis=1)
    return waveform.model_copy(
        update={
            "buckets": buckets,
            "min": [_round(row) for row in lows],
            "max": [_round(row) for row in highs],
        }
    )
