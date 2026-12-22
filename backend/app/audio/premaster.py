"""Pre-master analysis: what mastering needs beyond the general ``AnalysisReport``.

Adds the seven mastering bands, loudness over time, representative sections, per-band
stereo correlation, transient density, and input warnings. Metric definitions are in
docs/mastering-engine.md. Values that cannot be measured are ``None``, never guessed.
"""

import math

import numpy as np
from pydantic import BaseModel
from scipy import signal

from app.audio import analysis, dsp
from app.audio.types import MIN_DB, AudioBuffer, AudioError, FloatArray, power_to_db, to_db

# Bump when a measurement changes, so cached reports are recomputed.
ANALYSIS_VERSION = 2

BANDS: dict[str, tuple[float, float]] = {
    "sub_bass": (20.0, 60.0),
    "bass": (60.0, 250.0),
    "low_mid": (250.0, 500.0),
    "mid": (500.0, 2_000.0),
    "high_mid": (2_000.0, 6_000.0),
    "presence": (6_000.0, 10_000.0),
    "air": (10_000.0, 20_000.0),
}

_HOP_SECONDS = 0.1
_SHORT_TERM_SECONDS = 3.0
_MAX_TIMELINE_POINTS = 600
_MAX_SLICES = 300


class BandMeasure(BaseModel):
    low_hz: float
    high_hz: float
    # Share of the energy inside 20 Hz to 20 kHz (0 to 1).
    share: float
    # Band power minus the power of all bands, in dB: independent of overall loudness.
    relative_db: float
    # Left/right correlation inside the band. None for mono or silent bands.
    correlation: float | None


class TimelinePoint(BaseModel):
    time_seconds: float
    short_term_lufs: float | None


class Slice(BaseModel):
    """Peak and stereo image of one short stretch of the track, for drawing over time."""

    start_seconds: float
    true_peak_dbtp: float
    # Left/right correlation. None for mono audio and silent slices.
    correlation: float | None


class Section(BaseModel):
    """A 3 second window picked to represent one kind of moment in the track."""

    kind: str  # quietest | loudest | most_transient
    start_seconds: float
    end_seconds: float
    short_term_lufs: float | None
    crest_factor_db: float


class PremasterReport(BaseModel):
    analysis_version: int = ANALYSIS_VERSION
    base: analysis.AnalysisReport
    # None for bands that lie above the source's Nyquist frequency.
    bands: dict[str, BandMeasure | None]
    timeline: list[TimelinePoint]
    slices: list[Slice] = []
    sections: list[Section]
    # Onsets per second: a rise of at least 6 dB between neighbouring 10 ms frames.
    transient_density: float
    # Median crest factor of 3 s windows that are not silent.
    median_crest_factor_db: float | None
    # Level change when left and right are summed to mono, in dB (0 is fully compatible).
    mono_sum_change_db: float | None
    warnings: list[str]


def check_input(audio: AudioBuffer) -> None:
    """Raise if the buffer cannot be mastered at all."""
    if audio.ndim != 2 or audio.shape[0] not in (1, 2):
        raise AudioError("Mastering needs mono or stereo audio. Export a stereo mix first.")
    if audio.shape[1] == 0:
        raise AudioError("The audio is empty")
    if not np.isfinite(audio).all():
        raise AudioError("The audio contains invalid samples (NaN or infinity). Export it again.")
    if not np.any(audio):
        raise AudioError("The audio is completely silent")


def k_weighted_power(audio: AudioBuffer, sample_rate: int) -> FloatArray:
    """Mean square of the K-weighted signal, summed over channels, per 100 ms hop.

    The two BS.1770-4 filter stages are designed here from their analog parameters, so
    this is independent of pyloudnorm and is used to cross-check it in the tests.
    """
    f0, gain, q = 1681.974450955533, 3.999843853973347, 0.7071752369554196
    k = math.tan(math.pi * f0 / sample_rate)
    vh = 10.0 ** (gain / 20.0)
    vb = vh**0.4996667741545416
    a0 = 1.0 + k / q + k * k
    shelf = [
        (vh + vb * k / q + k * k) / a0,
        2.0 * (k * k - vh) / a0,
        (vh - vb * k / q + k * k) / a0,
        1.0,
        2.0 * (k * k - 1.0) / a0,
        (1.0 - k / q + k * k) / a0,
    ]
    f0, q = 38.13547087602444, 0.5003270373238773
    k = math.tan(math.pi * f0 / sample_rate)
    a0 = 1.0 + k / q + k * k
    highpass = [1.0, -2.0, 1.0, 1.0, 2.0 * (k * k - 1.0) / a0, (1.0 - k / q + k * k) / a0]
    sos = np.array([shelf, highpass])
    hop = max(1, round(_HOP_SECONDS * sample_rate))
    hops = -(-audio.shape[1] // hop)
    total = np.zeros(hops)
    for channel in audio:  # one channel at a time keeps memory use down
        weighted = np.zeros(hops * hop)
        weighted[: channel.size] = signal.sosfilt(sos, channel.astype(np.float64))
        total += np.square(weighted).reshape(hops, hop).mean(axis=1)
    return total


def _short_term(power: FloatArray) -> FloatArray:
    """Short-term loudness (3 s windows, every 100 ms). Empty if shorter than 3 s."""
    window = round(_SHORT_TERM_SECONDS / _HOP_SECONDS)
    if power.size < window:
        return np.empty(0)
    cumulative = np.concatenate([[0.0], np.cumsum(power)])
    mean = (cumulative[window:] - cumulative[:-window]) / window
    return np.asarray(-0.691 + 10.0 * np.log10(np.maximum(mean, 1e-12)))


def bands(audio: AudioBuffer, sample_rate: int) -> dict[str, BandMeasure | None]:
    """Energy per mastering band (mean of the channels' Welch spectra) and its correlation."""
    data = audio.astype(np.float64)
    nperseg = min(8192, max(256, data.shape[1]))
    if data.shape[1] < nperseg:
        data = np.pad(data, ((0, 0), (0, nperseg - data.shape[1])))
    freqs, psd = signal.welch(data, fs=sample_rate, nperseg=nperseg, axis=-1)
    power = psd.mean(axis=0)
    cross = None
    if data.shape[0] == 2:
        _, cross = signal.csd(data[0], data[1], fs=sample_rate, nperseg=nperseg)
    nyquist = sample_rate / 2.0
    audible = (freqs >= 20.0) & (freqs < min(20_000.0, nyquist))
    total = float(power[audible].sum())
    result: dict[str, BandMeasure | None] = {}
    for name, (low, high) in BANDS.items():
        if low >= nyquist * 0.95:
            result[name] = None
            continue
        top = min(high, nyquist)
        mask = (freqs >= low) & (freqs < top)
        energy = float(power[mask].sum())
        correlation = None
        if cross is not None and energy > 0:
            left, right = float(psd[0][mask].sum()), float(psd[1][mask].sum())
            if left > 0 and right > 0:
                raw = float(np.real(cross[mask]).sum()) / math.sqrt(left * right)
                correlation = float(np.clip(raw, -1.0, 1.0))
        result[name] = BandMeasure(
            low_hz=low,
            high_hz=top,
            share=energy / total if total > 0 else 0.0,
            relative_db=power_to_db(energy / total) if total > 0 else MIN_DB,
            correlation=correlation,
        )
    return result


def _crest(window: AudioBuffer) -> float | None:
    mean = float(np.mean(np.square(window.astype(np.float64))))
    peak = float(np.abs(window).max(initial=0.0))
    if mean < 1e-8 or peak == 0:  # below about -80 dBFS
        return None
    return 20.0 * math.log10(peak / math.sqrt(mean))


def _transient_density(audio: AudioBuffer, sample_rate: int) -> float:
    frames = analysis.frame_rms_db(audio, sample_rate, 0.01)
    if frames.size < 2:
        return 0.0
    rising = (np.diff(frames) >= 6.0) & (frames[1:] > -50.0)
    onsets = np.count_nonzero(rising[1:] & ~rising[:-1]) + int(rising[0])
    return float(onsets / (audio.shape[1] / sample_rate))


def _sections(audio: AudioBuffer, sample_rate: int, short: FloatArray) -> list[Section]:
    window = round(_SHORT_TERM_SECONDS * sample_rate)
    candidates: list[tuple[int, float, float]] = []
    for index in range(0, short.size, 10):  # one candidate per second
        start = round(index * _HOP_SECONDS * sample_rate)
        crest = _crest(audio[:, start : start + window])
        if crest is not None and short[index] > -70.0:
            candidates.append((index, float(short[index]), crest))
    if not candidates:
        return []
    picks = {
        "quietest": min(candidates, key=lambda c: c[1]),
        "loudest": max(candidates, key=lambda c: c[1]),
        "most_transient": max(candidates, key=lambda c: c[2]),
    }
    return [
        Section(
            kind=kind,
            start_seconds=index * _HOP_SECONDS,
            end_seconds=index * _HOP_SECONDS + _SHORT_TERM_SECONDS,
            short_term_lufs=lufs,
            crest_factor_db=crest,
        )
        for kind, (index, lufs, crest) in picks.items()
    ]


def _slices(audio: AudioBuffer, sample_rate: int) -> list[Slice]:
    """At most ``_MAX_SLICES`` equal stretches, none shorter than 100 ms."""
    size = max(round(_HOP_SECONDS * sample_rate), math.ceil(audio.shape[1] / _MAX_SLICES))
    envelope = dsp.peak_envelope(audio, sample_rate, true_peak=True)
    result = []
    for start in range(0, audio.shape[1], size):
        correlation = None
        if audio.shape[0] == 2:
            left, right = audio[:, start : start + size].astype(np.float64)
            power = math.sqrt(float(left @ left) * float(right @ right))
            if power > 1e-8 * left.size:
                correlation = round(float(np.clip((left @ right) / power, -1.0, 1.0)), 3)
        result.append(
            Slice(
                start_seconds=round(start / sample_rate, 3),
                true_peak_dbtp=round(to_db(float(envelope[start : start + size].max())), 2),
                correlation=correlation,
            )
        )
    return result


def analyze(audio: AudioBuffer, sample_rate: int) -> PremasterReport:
    check_input(audio)
    base = analysis.analyze(audio, sample_rate)
    short = _short_term(k_weighted_power(audio, sample_rate))
    step = max(1, math.ceil(short.size / _MAX_TIMELINE_POINTS))
    timeline = [
        TimelinePoint(
            # The time is the end of the 3 s window, as on a loudness meter.
            time_seconds=round(i * _HOP_SECONDS + _SHORT_TERM_SECONDS, 1),
            short_term_lufs=float(short[i]) if short[i] > -70.0 else None,
        )
        for i in range(0, short.size, step)
    ]
    window = round(_SHORT_TERM_SECONDS * sample_rate)
    crests = [
        crest
        for start in range(0, audio.shape[1], window)
        if (crest := _crest(audio[:, start : start + window])) is not None
    ]
    mono_change = None
    if audio.shape[0] == 2:
        side_power = float(np.mean(np.square(audio.astype(np.float64))))
        mono_power = float(np.mean(np.square(dsp.to_channels(audio, 1).astype(np.float64))))
        mono_change = power_to_db(mono_power) - power_to_db(side_power)
    report = PremasterReport(
        base=base,
        bands=bands(audio, sample_rate),
        timeline=timeline,
        slices=_slices(audio, sample_rate),
        sections=_sections(audio, sample_rate, short),
        transient_density=_transient_density(audio, sample_rate),
        median_crest_factor_db=float(np.median(crests)) if crests else None,
        mono_sum_change_db=mono_change,
        warnings=[],
    )
    report.warnings = input_warnings(report)
    return report


def input_warnings(report: PremasterReport) -> list[str]:
    """Observations about the source. They inform the user and never change the audio."""
    base = report.base
    notes = []
    if base.loudness.integrated_lufs is None:
        notes.append("Integrated loudness could not be measured: the audio is too short or quiet.")
    if base.clipping.has_clipping:
        notes.append(
            f"The source has {base.clipping.clip_events} clipped passages. Mastering cannot "
            "restore them; export the mix again with more headroom if you can."
        )
    elif base.clipping.intersample_overs:
        notes.append("The source has peaks between samples above 0 dBTP.")
    if base.levels.psr_db is not None and base.levels.psr_db < 7.0:
        notes.append(
            f"The source already looks heavily limited (PSR {base.levels.psr_db:.1f} dB). "
            "A mix without a limiter on its master bus gives mastering more room."
        )
    if base.silence.silent_ratio > 0.3:
        notes.append(f"{base.silence.silent_ratio:.0%} of the audio is silence.")
    if base.stereo.correlation < -0.2:
        notes.append("Left and right are mostly out of phase: the mix may vanish in mono.")
    elif report.mono_sum_change_db is not None and report.mono_sum_change_db < -4.5:
        notes.append(f"The level drops {-report.mono_sum_change_db:.1f} dB in mono.")
    if abs(base.levels.dc_offset) > 0.005:
        notes.append("The audio has a DC offset, which wastes headroom.")
    if base.sample_rate < 44_100:
        notes.append(f"The source is only {base.sample_rate} Hz, so high frequencies are missing.")
    return notes
