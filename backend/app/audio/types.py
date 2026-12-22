import numpy as np
import numpy.typing as npt

# Audio is always float32 shaped (channels, frames).
AudioBuffer = npt.NDArray[np.float32]
FloatArray = npt.NDArray[np.float64]

# Below this level a signal counts as digital silence when converting to decibels.
MIN_DB = -120.0


class AudioError(Exception):
    """Audio could not be read, processed, or written."""


def to_db(value: float, floor: float = MIN_DB) -> float:
    """Convert a linear amplitude to decibels, clamped at ``floor``."""
    if value <= 0 or not np.isfinite(value):
        return floor
    return max(floor, float(20.0 * np.log10(value)))


def power_to_db(value: float, floor: float = MIN_DB) -> float:
    """Convert a power (mean square) to decibels, clamped at ``floor``."""
    if value <= 0 or not np.isfinite(value):
        return floor
    return max(floor, float(10.0 * np.log10(value)))


def db_to_gain(db: float) -> float:
    return float(10.0 ** (db / 20.0))


def as_buffer(audio: npt.ArrayLike) -> AudioBuffer:
    """Return audio as a contiguous float32 (channels, frames) array. 1-D input is mono."""
    array = np.asarray(audio, dtype=np.float32)
    if array.ndim == 1:
        array = array[np.newaxis, :]
    if array.ndim != 2:
        raise AudioError(f"Audio must be 1-D or 2-D, got shape {array.shape}")
    return np.ascontiguousarray(array)
