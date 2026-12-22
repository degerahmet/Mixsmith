"""Building blocks: gain, panning, channel conversion, resampling, filters, and limiting."""

import math
from collections.abc import Callable

import librosa
import numpy as np
from scipy import signal

from app.audio.types import AudioBuffer, AudioError, FloatArray, as_buffer, db_to_gain

# Frames processed at a time when oversampling, so long files do not need gigabytes.
_CHUNK_FRAMES = 1 << 17
_CHUNK_PAD = 64


def apply_gain(audio: AudioBuffer, gain_db: float) -> AudioBuffer:
    if gain_db == 0:
        return audio
    return (audio * np.float32(db_to_gain(gain_db))).astype(np.float32)


def pan(audio: AudioBuffer, position: float) -> AudioBuffer:
    """Pan to stereo. ``position`` runs from -1 (left) through 0 (center) to 1 (right).

    Mono sources use a constant-power law (-3 dB per side at center). Stereo sources use
    a balance control: center leaves both sides untouched, and turning one way only
    attenuates the opposite side. More than two channels are downmixed first.
    """
    if not -1.0 <= position <= 1.0:
        raise AudioError("Pan must be between -1 and 1")
    theta = (position + 1.0) * math.pi / 4.0
    if audio.shape[0] == 1:
        mono = audio[0]
        return np.stack([mono * math.cos(theta), mono * math.sin(theta)]).astype(np.float32)
    stereo = to_channels(audio, 2)
    if position == 0:
        return stereo
    left = min(1.0, math.sqrt(2.0) * math.cos(theta))
    right = min(1.0, math.sqrt(2.0) * math.sin(theta))
    return np.stack([stereo[0] * left, stereo[1] * right]).astype(np.float32)


def to_channels(audio: AudioBuffer, channels: int) -> AudioBuffer:
    """Convert between mono, stereo, and multichannel audio.

    Mono to stereo copies the signal to both sides at full level (use ``pan`` for a
    constant-power spread). Stereo to mono averages the sides. 5.1 (L R C LFE Ls Rs)
    folds down with ITU-R BS.775 coefficients and drops the LFE; other layouts send
    even channels left and odd channels right.
    """
    current = audio.shape[0]
    if current == channels:
        return audio
    if channels not in (1, 2):
        raise AudioError("Audio can only be converted to mono or stereo")
    if current == 1:
        return np.repeat(audio, 2, axis=0)
    if current == 6:
        k = np.float32(1.0 / math.sqrt(2.0))
        left = audio[0] + k * audio[2] + k * audio[4]
        right = audio[1] + k * audio[2] + k * audio[5]
        stereo = np.stack([left, right]) / np.float32(1.0 + 2.0 * k)
    elif current == 2:
        stereo = audio
    else:
        stereo = np.stack([audio[0::2].mean(axis=0), audio[1::2].mean(axis=0)])
    if channels == 2:
        return as_buffer(stereo)
    return as_buffer(stereo.mean(axis=0, keepdims=True))


def resample(audio: AudioBuffer, source_rate: int, target_rate: int) -> AudioBuffer:
    """High-quality sample-rate conversion (SoX VHQ through librosa). Deterministic."""
    if source_rate == target_rate:
        return audio
    resampled = librosa.resample(
        audio, orig_sr=source_rate, target_sr=target_rate, res_type="soxr_vhq", axis=-1
    )
    return as_buffer(resampled)


def butterworth(
    audio: AudioBuffer,
    sample_rate: int,
    *,
    kind: str,
    frequency_hz: float,
    slope_db_per_octave: int,
) -> AudioBuffer:
    """High-pass or low-pass Butterworth filter. Each 6 dB/octave of slope adds one order."""
    nyquist = sample_rate / 2.0
    # A cutoff at or above Nyquist means a low-pass does nothing and a high-pass removes all.
    if frequency_hz >= nyquist * 0.999:
        return audio if kind == "lowpass" else np.zeros_like(audio)
    order = max(1, slope_db_per_octave // 6)
    sos = signal.butter(order, frequency_hz, btype=kind, fs=sample_rate, output="sos")
    return as_buffer(signal.sosfilt(sos, audio.astype(np.float64), axis=-1))


def oversampling_factor(sample_rate: int) -> int:
    """How much to oversample for true-peak estimation (ITU-R BS.1770-4, Annex 2)."""
    if sample_rate < 96_000:
        return 4
    if sample_rate < 192_000:
        return 2
    return 1


def peak_envelope(audio: AudioBuffer, sample_rate: int, *, true_peak: bool) -> FloatArray:
    """Highest absolute level across channels for each frame.

    With ``true_peak``, each frame's value is the highest of its oversampled
    sub-samples, which catches inter-sample peaks that a D/A converter would produce.
    """
    if not true_peak:
        return np.abs(audio).max(axis=0).astype(np.float64)
    factor = oversampling_factor(sample_rate)
    frames = audio.shape[1]
    if factor == 1:
        return np.abs(audio).max(axis=0).astype(np.float64)
    envelope = np.empty(frames, dtype=np.float64)
    for start in range(0, frames, _CHUNK_FRAMES):
        stop = min(frames, start + _CHUNK_FRAMES)
        lo = max(0, start - _CHUNK_PAD)
        hi = min(frames, stop + _CHUNK_PAD)
        chunk = audio[:, lo:hi].astype(np.float64)
        up = signal.resample_poly(chunk, factor, 1, axis=-1)
        offset = (start - lo) * factor
        up = up[:, offset : offset + (stop - start) * factor]
        envelope[start:stop] = np.abs(up).max(axis=0).reshape(stop - start, factor).max(axis=1)
    return envelope


def true_peak(audio: AudioBuffer, sample_rate: int) -> float:
    """Oversampled true-peak estimate, as a linear amplitude."""
    if audio.size == 0:
        return 0.0
    return float(peak_envelope(audio, sample_rate, true_peak=True).max())


def stereo_width(
    audio: AudioBuffer, sample_rate: int, *, width: float, mono_below_hz: float | None = None
) -> AudioBuffer:
    """Scale the side signal: 0 is mono, 1 leaves the image alone, 2 doubles the side.

    With ``mono_below_hz`` the side signal is also high-passed (zero phase, so the stereo
    image above the corner keeps its timing), which centers the low end. Mono input is
    returned unchanged: widening it would invent stereo information that is not there.
    The mid signal is never touched, so the mono sum stays exactly the same.
    """
    if audio.shape[0] == 1:
        return audio
    stereo = to_channels(audio, 2).astype(np.float64)
    mid = (stereo[0] + stereo[1]) / 2.0
    side = (stereo[0] - stereo[1]) / 2.0 * width
    if mono_below_hz is not None and side.size > 32 and mono_below_hz < sample_rate / 2.0:
        sos = signal.butter(2, mono_below_hz, btype="highpass", fs=sample_rate, output="sos")
        side = signal.sosfiltfilt(sos, side)
    return as_buffer(np.stack([mid + side, mid - side]))


def saturate(
    audio: AudioBuffer, sample_rate: int, *, drive_db: float, oversampling: int = 4
) -> AudioBuffer:
    """tanh saturation at a higher sample rate, so its harmonics do not alias back.

    Level-matched like the ``saturation`` effect: the result is divided by the drive.
    Works in overlapping chunks, so long files need little extra memory; the padding is
    longer than the resampling filter, so chunk borders are exact.
    """
    factor = min(oversampling, oversampling_factor(sample_rate))
    drive = db_to_gain(drive_db)
    if factor <= 1:
        return as_buffer(np.tanh(audio.astype(np.float64) * drive) / drive)
    frames = audio.shape[1]
    out = np.empty_like(audio)
    for start in range(0, frames, _CHUNK_FRAMES):
        stop = min(frames, start + _CHUNK_FRAMES)
        lo = max(0, start - _CHUNK_PAD)
        hi = min(frames, stop + _CHUNK_PAD)
        up = signal.resample_poly(audio[:, lo:hi].astype(np.float64) * drive, factor, 1, axis=-1)
        down = signal.resample_poly(np.tanh(up) / drive, 1, factor, axis=-1)
        out[:, start:stop] = down[:, start - lo : stop - lo]
    return out


def limit(
    audio: AudioBuffer,
    sample_rate: int,
    *,
    ceiling_db: float = -1.0,
    input_gain_db: float = 0.0,
    release_ms: float = 100.0,
    lookahead_ms: float = 5.0,
    true_peak_mode: bool = True,
    on_gain: Callable[[FloatArray], None] | None = None,
) -> AudioBuffer:
    """Look-ahead brickwall limiter that keeps peaks at or below ``ceiling_db``.

    Rendering is offline, so the look-ahead reads future samples directly and adds no
    latency. The gain needed at each frame is spread back over the look-ahead window
    with a moving average, so gain reduction is complete before the peak arrives. Gain
    recovers with an exponential release. With ``true_peak_mode`` the detector uses
    oversampled peaks, so inter-sample overs are caught too. A final clip at the ceiling
    catches anything the smoothing let through (rare, and only by a fraction of a dB).
    ``on_gain`` receives the gain applied to each frame, for gain reduction metering.
    """
    x = apply_gain(audio, input_gain_db)
    frames = x.shape[1]
    if frames == 0:
        return x
    ceiling = db_to_gain(ceiling_db)
    peaks = peak_envelope(x, sample_rate, true_peak=true_peak_mode)
    required = np.minimum(1.0, ceiling / np.maximum(peaks, 1e-12))
    if required.min() >= 1.0:
        if on_gain is not None:
            on_gain(np.ones(frames, dtype=np.float64))
        return x

    lookahead = max(1, round(lookahead_ms * sample_rate / 1000.0))
    block = 32
    blocks = -(-frames // block)
    padded = np.ones(blocks * block, dtype=np.float64)
    padded[:frames] = required
    block_min = padded.reshape(blocks, block).min(axis=1)

    # Minimum over this block and the next `span` blocks: the look-ahead window.
    span = -(-lookahead // block) + 1
    ahead = np.concatenate([block_min, np.ones(span)])
    window_min = np.lib.stride_tricks.sliding_window_view(ahead, span + 1).min(axis=1)[:blocks]

    # Exponential release, block by block. Gain may drop instantly, but rises slowly.
    alpha = math.exp(-block / max(1e-9, release_ms / 1000.0 * sample_rate))
    gains = np.empty(blocks, dtype=np.float64)
    gain = 1.0
    for index, target in enumerate(window_min.tolist()):
        gain = target if target < gain else gain * alpha + target * (1.0 - alpha)
        gains[index] = gain

    # Moving average over the look-ahead: smooth, and never above what any frame needs.
    stepped = np.repeat(gains, block)[:frames]
    history = np.concatenate([np.full(lookahead, stepped[0]), stepped])
    cumulative = np.concatenate([[0.0], np.cumsum(history)])
    smooth = (cumulative[lookahead + 1 :] - cumulative[:frames]) / (lookahead + 1)

    if on_gain is not None:
        on_gain(smooth)
    limited = x.astype(np.float64) * smooth
    return as_buffer(np.clip(limited, -ceiling, ceiling))
