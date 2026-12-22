"""Generated test signals and audio file fixtures. No binary files live in the repository."""

from pathlib import Path

import numpy as np
import soundfile as sf

from app.audio.types import AudioBuffer

SR = 48_000


def sine(
    frequency: float = 1000.0,
    seconds: float = 1.0,
    *,
    amplitude: float = 0.5,
    sample_rate: int = SR,
    channels: int = 1,
    phase: float = 0.0,
) -> AudioBuffer:
    t = np.arange(round(seconds * sample_rate)) / sample_rate
    wave = amplitude * np.sin(2 * np.pi * frequency * t + phase)
    return np.tile(wave, (channels, 1)).astype(np.float32)


def noise(
    seconds: float = 1.0,
    *,
    amplitude: float = 0.1,
    sample_rate: int = SR,
    channels: int = 1,
    seed: int = 0,
) -> AudioBuffer:
    rng = np.random.default_rng(seed)
    frames = round(seconds * sample_rate)
    return (rng.standard_normal((channels, frames)) * amplitude).astype(np.float32)


def silence(seconds: float, *, sample_rate: int = SR, channels: int = 1) -> AudioBuffer:
    return np.zeros((channels, round(seconds * sample_rate)), dtype=np.float32)


def impulse(
    seconds: float, at_seconds: float, *, sample_rate: int = SR, amplitude: float = 0.5
) -> AudioBuffer:
    audio = silence(seconds, sample_rate=sample_rate)
    audio[0, round(at_seconds * sample_rate)] = amplitude
    return audio


def concat(*parts: AudioBuffer) -> AudioBuffer:
    return np.concatenate(parts, axis=1)


def level_db(audio: AudioBuffer) -> float:
    """Peak level in dBFS."""
    return float(20 * np.log10(np.abs(audio).max()))


def rms_db(audio: AudioBuffer) -> float:
    return float(10 * np.log10(np.mean(np.square(audio.astype(np.float64)))))


SUBTYPES = {
    "wav": ("WAV", "PCM_24"),
    "flac": ("FLAC", "PCM_16"),
    "aiff": ("AIFF", "PCM_16"),
    "mp3": ("MP3", "MPEG_LAYER_III"),
}


def write_file(
    path: Path,
    audio: AudioBuffer,
    *,
    sample_rate: int = SR,
    container: str | None = None,
    subtype: str | None = None,
) -> Path:
    """Write a fixture file. The container defaults to what the extension says."""
    extension = path.suffix.lower().lstrip(".")
    kind = {"aif": "aiff"}.get(extension, extension)
    default_container, default_subtype = SUBTYPES[kind]
    sf.write(
        str(path),
        audio.T,
        sample_rate,
        format=container or default_container,
        subtype=subtype or default_subtype,
    )
    return path
