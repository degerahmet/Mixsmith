"""Measurements: loudness, levels, dynamics, spectrum, clipping, stereo image, silence.

``analyze`` runs everything on one buffer and returns an ``AnalysisReport``.
``masking`` compares several tracks and reports frequency bands where they compete.

Level conventions: RMS and band levels are AES17-style dBFS, so a full-scale sine reads
0 dBFS (not -3). Loudness follows ITU-R BS.1770-4 / EBU R 128 via pyloudnorm.
"""

import math
import warnings
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np
import pyloudnorm
from pydantic import BaseModel
from scipy import signal

from app.audio import dsp
from app.audio.types import MIN_DB, AudioBuffer, FloatArray, power_to_db, to_db

# A full-scale sine has an RMS of 1/sqrt(2); AES17 reads it as 0 dBFS.
_AES17_OFFSET_DB = 3.0103

# pyloudnorm needs at least one 400 ms gating block, and 3 s for loudness range.
_MIN_LOUDNESS_SECONDS = 0.4
_MIN_LRA_SECONDS = 3.0


class LoudnessStats(BaseModel):
    # None when the audio is too short or too quiet to gate (below -70 LUFS).
    integrated_lufs: float | None
    loudness_range_lu: float | None
    max_momentary_lufs: float | None
    max_short_term_lufs: float | None


class ChannelLevels(BaseModel):
    rms_dbfs: float
    sample_peak_dbfs: float


class LevelStats(BaseModel):
    rms_dbfs: float
    sample_peak_dbfs: float
    true_peak_dbtp: float
    crest_factor_db: float
    # Peak to loudness ratio: true peak minus integrated loudness.
    plr_db: float | None
    # Peak to short-term loudness ratio: true peak minus the loudest 3 s window.
    psr_db: float | None
    dc_offset: float
    channels: list[ChannelLevels]


class SpectrumBand(BaseModel):
    center_hz: float
    low_hz: float
    high_hz: float
    level_db: float


class Spectrum(BaseModel):
    bands_per_octave: int
    bands: list[SpectrumBand]
    centroid_hz: float
    rolloff_hz: float
    # Least-squares slope of band levels per octave, between 50 Hz and 10 kHz.
    tilt_db_per_octave: float
    # Share of energy in broad ranges: sub, low, low_mid, mid, high_mid, high.
    energy_distribution: dict[str, float]


class ClipEvent(BaseModel):
    channel: int
    start_seconds: float
    samples: int


class ClippingReport(BaseModel):
    has_clipping: bool
    threshold_dbfs: float
    clipped_samples: int
    clip_events: int
    # Frames whose oversampled peak exceeds 0 dBFS although every sample is below it.
    intersample_overs: int
    # The first events only, so reports stay small.
    events: list[ClipEvent]


class StereoReport(BaseModel):
    channels: int
    is_mono: bool
    # Pearson correlation of left and right: 1 is mono, 0 unrelated, -1 out of phase.
    correlation: float
    min_window_correlation: float
    negative_correlation_ratio: float
    # Side level relative to mid level. Very negative means narrow, near 0 means very wide.
    side_to_mid_db: float
    # Left RMS minus right RMS.
    balance_db: float


class SilenceRegion(BaseModel):
    start_seconds: float
    end_seconds: float


class SilenceReport(BaseModel):
    threshold_dbfs: float
    min_duration_seconds: float
    is_silent: bool
    leading_seconds: float
    trailing_seconds: float
    silent_ratio: float
    regions: list[SilenceRegion]


class AnalysisReport(BaseModel):
    sample_rate: int
    channels: int
    frames: int
    duration_seconds: float
    loudness: LoudnessStats
    levels: LevelStats
    spectrum: Spectrum
    clipping: ClippingReport
    stereo: StereoReport
    silence: SilenceReport


def analyze(audio: AudioBuffer, sample_rate: int) -> AnalysisReport:
    """Every measurement for one buffer."""
    loud = loudness(audio, sample_rate)
    return AnalysisReport(
        sample_rate=sample_rate,
        channels=audio.shape[0],
        frames=audio.shape[1],
        duration_seconds=audio.shape[1] / sample_rate,
        loudness=loud,
        levels=levels(audio, sample_rate, loud),
        spectrum=spectrum(audio, sample_rate),
        clipping=clipping(audio, sample_rate),
        stereo=stereo(audio, sample_rate),
        silence=silence(audio, sample_rate),
    )


# Loudness


def _finite(value: float) -> float | None:
    return float(value) if math.isfinite(value) else None


def loudness(audio: AudioBuffer, sample_rate: int) -> LoudnessStats:
    """Integrated loudness, loudness range, and the loudest momentary and short-term values.

    Surround layouts are folded to stereo first; BS.1770 weights only up to 5 channels.
    """
    duration = audio.shape[1] / sample_rate
    if duration < _MIN_LOUDNESS_SECONDS:
        return LoudnessStats(
            integrated_lufs=None,
            loudness_range_lu=None,
            max_momentary_lufs=None,
            max_short_term_lufs=None,
        )
    data = audio if audio.shape[0] <= 2 else dsp.to_channels(audio, 2)
    frames_first = data.T.astype(np.float64)
    meter = pyloudnorm.Meter(sample_rate)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        integrated = _finite(meter.integrated_loudness(frames_first))
        momentary = [v for v in meter.blockwise_loudness if math.isfinite(v)]
        lra: float | None = None
        short_term: list[float] = []
        if duration >= _MIN_LRA_SECONDS:
            lra = _finite(meter.loudness_range(frames_first))
            short_term = [v for v in meter.blockwise_loudness if math.isfinite(v)]
    return LoudnessStats(
        integrated_lufs=integrated,
        loudness_range_lu=lra,
        max_momentary_lufs=max(momentary) if momentary else None,
        max_short_term_lufs=max(short_term) if short_term else None,
    )


# Levels and dynamics


def _rms_dbfs(samples: FloatArray) -> float:
    if samples.size == 0:
        return MIN_DB
    return power_to_db(float(np.mean(np.square(samples)))) + _AES17_OFFSET_DB


def levels(audio: AudioBuffer, sample_rate: int, loud: LoudnessStats | None = None) -> LevelStats:
    loud = loud or loudness(audio, sample_rate)
    data = audio.astype(np.float64)
    peak = float(np.abs(data).max()) if data.size else 0.0
    tp_db = to_db(dsp.true_peak(audio, sample_rate))
    rms_db = _rms_dbfs(data)
    peak_db = to_db(peak)
    return LevelStats(
        rms_dbfs=rms_db,
        sample_peak_dbfs=peak_db,
        true_peak_dbtp=tp_db,
        # Peak over true RMS: 3.01 dB for a sine, 0 dB for a square wave.
        crest_factor_db=(peak_db - rms_db + _AES17_OFFSET_DB) if peak > 0 else 0.0,
        plr_db=tp_db - loud.integrated_lufs if loud.integrated_lufs is not None else None,
        psr_db=tp_db - loud.max_short_term_lufs if loud.max_short_term_lufs is not None else None,
        dc_offset=float(data.mean()) if data.size else 0.0,
        channels=[
            ChannelLevels(
                rms_dbfs=_rms_dbfs(channel),
                sample_peak_dbfs=to_db(float(np.abs(channel).max()) if channel.size else 0.0),
            )
            for channel in data
        ],
    )


# Spectrum


def band_edges(
    sample_rate: int, bands_per_octave: int = 3, low_hz: float = 20.0, high_hz: float = 20_000.0
) -> list[tuple[float, float, float]]:
    """Fractional-octave bands (low, center, high) on the base-2 grid around 1 kHz."""
    top = min(high_hz, sample_rate / 2.0)
    step = 2.0 ** (1.0 / bands_per_octave)
    half = 2.0 ** (1.0 / (2 * bands_per_octave))
    first = math.ceil(math.log(low_hz / 1000.0, step))
    last = math.floor(math.log(top / 1000.0, step))
    bands = []
    for index in range(first, last + 1):
        center = 1000.0 * step**index
        bands.append((center / half, center, min(center * half, sample_rate / 2.0)))
    return bands


def power_spectrum(audio: AudioBuffer, sample_rate: int) -> tuple[FloatArray, FloatArray]:
    """Welch power spectral density of the mono sum: (frequencies, power per Hz)."""
    mono = audio.astype(np.float64).mean(axis=0)
    nperseg = min(8192, max(256, 1 << (max(1, mono.size).bit_length() - 1)))
    if mono.size < nperseg:
        mono = np.pad(mono, (0, nperseg - mono.size))
    freqs, psd = signal.welch(mono, fs=sample_rate, nperseg=nperseg, window="hann")
    return freqs.astype(np.float64), psd.astype(np.float64)


def _band_powers(
    freqs: FloatArray, psd: FloatArray, bands: Sequence[tuple[float, float, float]]
) -> FloatArray:
    df = float(freqs[1] - freqs[0]) if freqs.size > 1 else 1.0
    powers = np.zeros(len(bands))
    for index, (low, _center, high) in enumerate(bands):
        mask = (freqs >= low) & (freqs < high)
        if not mask.any():
            # Narrow low bands may fall between bins: use the nearest bin.
            mask = np.zeros_like(freqs, dtype=bool)
            mask[int(np.argmin(np.abs(freqs - _center)))] = True
            powers[index] = float(psd[mask].sum()) * min(df, high - low)
        else:
            powers[index] = float(psd[mask].sum()) * df
    return powers


_RANGES = {
    "sub": (20.0, 60.0),
    "low": (60.0, 250.0),
    "low_mid": (250.0, 500.0),
    "mid": (500.0, 2_000.0),
    "high_mid": (2_000.0, 6_000.0),
    "high": (6_000.0, 20_000.0),
}


def spectrum(audio: AudioBuffer, sample_rate: int, bands_per_octave: int = 3) -> Spectrum:
    freqs, psd = power_spectrum(audio, sample_rate)
    bands = band_edges(sample_rate, bands_per_octave)
    powers = _band_powers(freqs, psd, bands)
    level_db = [power_to_db(p) + _AES17_OFFSET_DB for p in powers]

    total = float(psd.sum())
    if total > 0:
        centroid = float((freqs * psd).sum() / total)
        cumulative = np.cumsum(psd)
        rolloff = float(freqs[int(np.searchsorted(cumulative, 0.85 * cumulative[-1]))])
    else:
        centroid = rolloff = 0.0

    centers = np.array([center for _low, center, _high in bands])
    fit = (centers >= 50.0) & (centers <= 10_000.0) & (np.array(level_db) > MIN_DB + 1)
    tilt = 0.0
    if fit.sum() >= 2:
        tilt = float(np.polyfit(np.log2(centers[fit]), np.array(level_db)[fit], 1)[0])

    energy = {}
    for name, (low, high) in _RANGES.items():
        mask = (freqs >= low) & (freqs < high)
        energy[name] = float(psd[mask].sum() / total) if total > 0 else 0.0

    return Spectrum(
        bands_per_octave=bands_per_octave,
        bands=[
            SpectrumBand(center_hz=center, low_hz=low, high_hz=high, level_db=level)
            for (low, center, high), level in zip(bands, level_db, strict=True)
        ],
        centroid_hz=centroid,
        rolloff_hz=rolloff,
        tilt_db_per_octave=tilt,
        energy_distribution=energy,
    )


# Clipping


def _runs(mask: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Start indices and lengths of True runs in a 1-D boolean array."""
    padded = np.concatenate([[False], mask, [False]]).astype(np.int8)
    edges = np.diff(padded)
    starts = np.flatnonzero(edges == 1)
    stops = np.flatnonzero(edges == -1)
    return starts, stops - starts


def clipping(
    audio: AudioBuffer,
    sample_rate: int,
    *,
    threshold_dbfs: float = -0.01,
    min_run: int = 3,
    max_events: int = 50,
) -> ClippingReport:
    """Find runs of ``min_run`` or more consecutive samples at or above the threshold.

    One full-scale sample is often just a hot peak; several in a row means a flattened
    waveform. Inter-sample overs are counted separately from the oversampled envelope.
    """
    threshold = 10.0 ** (threshold_dbfs / 20.0)
    events: list[ClipEvent] = []
    clipped = 0
    count = 0
    for channel, samples in enumerate(np.abs(audio)):
        starts, lengths = _runs(samples >= threshold)
        keep = lengths >= min_run
        clipped += int(lengths[keep].sum())
        count += int(keep.sum())
        for start, length in zip(starts[keep], lengths[keep], strict=True):
            if len(events) < max_events:
                events.append(
                    ClipEvent(
                        channel=channel,
                        start_seconds=float(start) / sample_rate,
                        samples=int(length),
                    )
                )
    events.sort(key=lambda event: (event.start_seconds, event.channel))
    envelope = dsp.peak_envelope(audio, sample_rate, true_peak=True) if audio.size else None
    overs = 0
    if envelope is not None:
        sample_peaks = np.abs(audio).max(axis=0)
        overs = int(np.count_nonzero((envelope > 1.0) & (sample_peaks < 1.0)))
    return ClippingReport(
        has_clipping=count > 0,
        threshold_dbfs=threshold_dbfs,
        clipped_samples=clipped,
        clip_events=count,
        intersample_overs=overs,
        events=events,
    )


# Stereo


def _correlation(left: FloatArray, right: FloatArray) -> float:
    left = left - left.mean()
    right = right - right.mean()
    denominator = math.sqrt(float(np.dot(left, left)) * float(np.dot(right, right)))
    if denominator == 0:
        # Silence on a side carries no phase information; treat it as compatible.
        return 1.0
    return float(np.dot(left, right) / denominator)


def stereo(audio: AudioBuffer, sample_rate: int, window_seconds: float = 0.5) -> StereoReport:
    channels = audio.shape[0]
    if channels == 1:
        return StereoReport(
            channels=1,
            is_mono=True,
            correlation=1.0,
            min_window_correlation=1.0,
            negative_correlation_ratio=0.0,
            side_to_mid_db=MIN_DB,
            balance_db=0.0,
        )
    data = dsp.to_channels(audio, 2).astype(np.float64)
    left, right = data[0], data[1]
    window = max(1, int(window_seconds * sample_rate))
    correlations = []
    for start in range(0, left.size, window):
        l_win, r_win = left[start : start + window], right[start : start + window]
        # Skip near-silent windows; their correlation is noise.
        if max(np.abs(l_win).max(initial=0.0), np.abs(r_win).max(initial=0.0)) > 1e-4:
            correlations.append(_correlation(l_win, r_win))
    mid = (left + right) / 2.0
    side = (left - right) / 2.0
    return StereoReport(
        channels=channels,
        is_mono=bool(np.array_equal(left, right)),
        correlation=_correlation(left, right),
        min_window_correlation=min(correlations) if correlations else 1.0,
        negative_correlation_ratio=(
            sum(1 for c in correlations if c < 0) / len(correlations) if correlations else 0.0
        ),
        side_to_mid_db=power_to_db(float(np.mean(side**2))) - power_to_db(float(np.mean(mid**2)))
        if np.any(mid)
        else 0.0,
        balance_db=_rms_dbfs(left) - _rms_dbfs(right),
    )


# Silence


def frame_rms_db(audio: AudioBuffer, sample_rate: int, frame_seconds: float) -> FloatArray:
    """RMS level in dBFS (AES17) of consecutive frames, loudest channel per frame."""
    frame = max(1, int(frame_seconds * sample_rate))
    frames = -(-audio.shape[1] // frame)
    padded = np.zeros((audio.shape[0], frames * frame), dtype=np.float64)
    padded[:, : audio.shape[1]] = audio
    power = np.square(padded).reshape(audio.shape[0], frames, frame).mean(axis=2).max(axis=0)
    with np.errstate(divide="ignore"):
        levels_db = 10.0 * np.log10(power) + _AES17_OFFSET_DB
    return np.maximum(levels_db, MIN_DB)


def silence(
    audio: AudioBuffer,
    sample_rate: int,
    *,
    threshold_dbfs: float = -60.0,
    min_duration_seconds: float = 0.5,
    frame_seconds: float = 0.01,
) -> SilenceReport:
    """Regions quieter than the threshold for at least ``min_duration_seconds``."""
    duration = audio.shape[1] / sample_rate
    levels_db = frame_rms_db(audio, sample_rate, frame_seconds)
    quiet = levels_db < threshold_dbfs
    frame = max(1, int(frame_seconds * sample_rate)) / sample_rate
    starts, lengths = _runs(quiet)
    regions = [
        SilenceRegion(
            start_seconds=float(start) * frame,
            end_seconds=min(duration, float(start + length) * frame),
        )
        for start, length in zip(starts, lengths, strict=True)
        if length * frame >= min_duration_seconds
    ]
    loud = np.flatnonzero(~quiet)
    if loud.size == 0:
        leading = trailing = duration
    else:
        leading = float(loud[0]) * frame
        trailing = max(0.0, duration - float(loud[-1] + 1) * frame)
    silent_time = sum(r.end_seconds - r.start_seconds for r in regions)
    return SilenceReport(
        threshold_dbfs=threshold_dbfs,
        min_duration_seconds=min_duration_seconds,
        is_silent=loud.size == 0,
        leading_seconds=leading,
        trailing_seconds=trailing,
        silent_ratio=silent_time / duration if duration else 1.0,
        regions=regions,
    )


# Frequency masking


@dataclass(frozen=True)
class MaskingInput:
    """One track for masking analysis."""

    id: int | str
    name: str
    audio: AudioBuffer
    sample_rate: int
    start_offset_seconds: float = 0.0


class MaskingBand(BaseModel):
    center_hz: float
    level_a_db: float
    level_b_db: float


class MaskingPair(BaseModel):
    track_a: int | str
    track_b: int | str
    name_a: str
    name_b: str
    # 0 to 1: how much the pair competes, weighting shared bands by how long both play.
    score: float
    time_overlap_ratio: float
    bands: list[MaskingBand]


class MaskingReport(BaseModel):
    bands_per_octave: int
    level_tolerance_db: float
    pairs: list[MaskingPair]


def _activity(item: MaskingInput, frame_seconds: float, threshold_dbfs: float) -> set[int]:
    """Mix-timeline frame indices where a track is audible."""
    levels_db = frame_rms_db(item.audio, item.sample_rate, frame_seconds)
    offset = round(item.start_offset_seconds / frame_seconds)
    return {int(i) + offset for i in np.flatnonzero(levels_db >= threshold_dbfs)}


def masking(
    tracks: Sequence[MaskingInput],
    *,
    bands_per_octave: int = 3,
    level_tolerance_db: float = 6.0,
    prominence_db: float = 12.0,
    floor_dbfs: float = -60.0,
) -> MaskingReport:
    """Report band-by-band competition between every pair of tracks.

    A band counts as contested when it is prominent in both tracks (within
    ``prominence_db`` of each track's loudest band, and above ``floor_dbfs``) and their
    levels there are within ``level_tolerance_db`` of each other. The score is the share
    of bands contested, weighted by how much of the time both tracks play together.
    This is a simple spectral-overlap heuristic, not a psychoacoustic masking model.
    """
    profiles = []
    for item in tracks:
        freqs, psd = power_spectrum(item.audio, item.sample_rate)
        bands = band_edges(item.sample_rate, bands_per_octave)
        powers = _band_powers(freqs, psd, bands)
        level_db = np.array([power_to_db(p) + _AES17_OFFSET_DB for p in powers])
        centers = [center for _low, center, _high in bands]
        profiles.append((dict(zip(centers, level_db.tolist(), strict=True)), level_db.max()))
    activity = [_activity(item, 0.1, floor_dbfs) for item in tracks]

    pairs: list[MaskingPair] = []
    for a in range(len(tracks)):
        for b in range(a + 1, len(tracks)):
            levels_a, max_a = profiles[a]
            levels_b, max_b = profiles[b]
            shared_centers = sorted(set(levels_a) & set(levels_b))
            union = activity[a] | activity[b]
            overlap = len(activity[a] & activity[b]) / len(union) if union else 0.0
            contested = [
                MaskingBand(center_hz=c, level_a_db=levels_a[c], level_b_db=levels_b[c])
                for c in shared_centers
                if levels_a[c] >= max(floor_dbfs, max_a - prominence_db)
                and levels_b[c] >= max(floor_dbfs, max_b - prominence_db)
                and abs(levels_a[c] - levels_b[c]) <= level_tolerance_db
            ]
            if not contested or overlap == 0:
                continue
            score = len(contested) / len(shared_centers) * overlap if shared_centers else 0.0
            pairs.append(
                MaskingPair(
                    track_a=tracks[a].id,
                    track_b=tracks[b].id,
                    name_a=tracks[a].name,
                    name_b=tracks[b].name,
                    score=round(score, 4),
                    time_overlap_ratio=round(overlap, 4),
                    bands=contested,
                )
            )
    pairs.sort(key=lambda pair: pair.score, reverse=True)
    return MaskingReport(
        bands_per_octave=bands_per_octave,
        level_tolerance_db=level_tolerance_db,
        pairs=pairs,
    )


# Comparison


class MetricDelta(BaseModel):
    a: float | None
    b: float | None
    # b minus a; None when either side could not be measured.
    delta: float | None


class BandDifference(BaseModel):
    center_hz: float
    # Band level relative to each version's overall RMS, so the comparison is
    # loudness-matched: b minus a, in dB. Positive means b has more of this band.
    delta_db: float


class ComparisonReport(BaseModel):
    metrics: dict[str, MetricDelta]
    # b minus a share of energy per broad range (sub, low, low_mid, mid, high_mid, high).
    energy_distribution_delta: dict[str, float]
    band_differences: list[BandDifference]
    # Plain-language summary of the largest differences.
    notes: list[str]


_COMPARED_METRICS: dict[str, Callable[[AnalysisReport], float | None]] = {
    "integrated_lufs": lambda r: r.loudness.integrated_lufs,
    "loudness_range_lu": lambda r: r.loudness.loudness_range_lu,
    "max_short_term_lufs": lambda r: r.loudness.max_short_term_lufs,
    "true_peak_dbtp": lambda r: r.levels.true_peak_dbtp,
    "rms_dbfs": lambda r: r.levels.rms_dbfs,
    "crest_factor_db": lambda r: r.levels.crest_factor_db,
    "plr_db": lambda r: r.levels.plr_db,
    "psr_db": lambda r: r.levels.psr_db,
    "spectral_centroid_hz": lambda r: r.spectrum.centroid_hz,
    "spectral_tilt_db_per_octave": lambda r: r.spectrum.tilt_db_per_octave,
    "stereo_correlation": lambda r: r.stereo.correlation,
    "side_to_mid_db": lambda r: r.stereo.side_to_mid_db,
    "duration_seconds": lambda r: r.duration_seconds,
}

# Band differences smaller than this are not worth a note.
_NOTABLE_BAND_DB = 3.0


def compare(a: AnalysisReport, b: AnalysisReport) -> ComparisonReport:
    """How version ``b`` differs from version ``a``, from two analysis reports."""
    metrics: dict[str, MetricDelta] = {}
    for name, read in _COMPARED_METRICS.items():
        va, vb = read(a), read(b)
        delta = None if va is None or vb is None else round(float(vb) - float(va), 3)
        metrics[name] = MetricDelta(a=va, b=vb, delta=delta)

    energy = {
        key: round(b.spectrum.energy_distribution.get(key, 0.0) - share, 4)
        for key, share in a.spectrum.energy_distribution.items()
    }
    bands_b = {round(band.center_hz, 1): band for band in b.spectrum.bands}
    differences = []
    for band in a.spectrum.bands:
        other = bands_b.get(round(band.center_hz, 1))
        if other is None or band.level_db <= MIN_DB or other.level_db <= MIN_DB:
            continue
        relative_a = band.level_db - a.levels.rms_dbfs
        relative_b = other.level_db - b.levels.rms_dbfs
        differences.append(
            BandDifference(center_hz=band.center_hz, delta_db=round(relative_b - relative_a, 2))
        )

    notes = []
    loud = metrics["integrated_lufs"].delta
    if loud is not None and abs(loud) >= 0.5:
        notes.append(f"B is {abs(loud):.1f} LU {'louder' if loud > 0 else 'quieter'} than A.")
    peak = metrics["true_peak_dbtp"].delta
    if peak is not None and abs(peak) >= 0.5:
        notes.append(f"B's true peak is {abs(peak):.1f} dB {'higher' if peak > 0 else 'lower'}.")
    crest = metrics["crest_factor_db"].delta
    if crest is not None and abs(crest) >= 1.0:
        notes.append(
            f"B is {'more dynamic' if crest > 0 else 'more compressed'} "
            f"(crest factor {crest:+.1f} dB)."
        )
    for difference in sorted(differences, key=lambda d: -abs(d.delta_db))[:3]:
        if abs(difference.delta_db) >= _NOTABLE_BAND_DB:
            notes.append(
                f"Loudness-matched, B has {abs(difference.delta_db):.1f} dB "
                f"{'more' if difference.delta_db > 0 else 'less'} around "
                f"{difference.center_hz:.0f} Hz."
            )
    width = metrics["side_to_mid_db"].delta
    if width is not None and abs(width) >= 3.0:
        notes.append(f"B is {'wider' if width > 0 else 'narrower'} ({width:+.1f} dB side/mid).")
    return ComparisonReport(
        metrics=metrics,
        energy_distribution_delta=energy,
        band_differences=differences,
        notes=notes,
    )
