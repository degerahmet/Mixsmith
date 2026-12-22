"""Loudness, levels, dynamics, spectrum, clipping, stereo, silence, waveform, and masking."""

import math

import numpy as np
import pytest

from app.audio import analysis, waveform
from tests.audio_signals import SR, concat, noise, silence, sine


def test_integrated_loudness_of_a_sine() -> None:
    # BS.1770: a 997 Hz sine in one channel reads its peak level minus 3.01 dB.
    report = analysis.loudness(sine(997.0, 10.0, amplitude=0.5), SR)
    assert report.integrated_lufs == pytest.approx(20 * math.log10(0.5) - 3.01, abs=0.1)
    assert report.max_momentary_lufs == pytest.approx(report.integrated_lufs, abs=0.1)
    assert report.max_short_term_lufs == pytest.approx(report.integrated_lufs, abs=0.1)


def test_loudness_adds_channels() -> None:
    mono = analysis.loudness(sine(997.0, 5.0, amplitude=0.25), SR).integrated_lufs
    stereo = analysis.loudness(sine(997.0, 5.0, amplitude=0.25, channels=2), SR).integrated_lufs
    assert mono is not None and stereo is not None
    assert stereo - mono == pytest.approx(3.01, abs=0.05)


def test_loudness_range_is_small_for_steady_and_large_for_varying_audio() -> None:
    steady = analysis.loudness(noise(30.0, amplitude=0.1), SR).loudness_range_lu
    varying = analysis.loudness(
        concat(noise(15.0, amplitude=0.02), noise(15.0, amplitude=0.2, seed=1)), SR
    ).loudness_range_lu
    assert steady is not None and varying is not None
    assert steady < 2.0
    assert varying > 15.0


def test_loudness_of_short_or_silent_audio_is_none() -> None:
    assert analysis.loudness(sine(997.0, 0.2), SR).integrated_lufs is None
    report = analysis.loudness(silence(5.0), SR)
    assert report.integrated_lufs is None
    assert report.max_momentary_lufs is None


def test_levels_of_a_sine() -> None:
    report = analysis.levels(sine(1000.0, 2.0, amplitude=0.5, channels=2), SR)
    assert report.sample_peak_dbfs == pytest.approx(-6.02, abs=0.01)
    assert report.rms_dbfs == pytest.approx(-6.02, abs=0.01)  # AES17: a sine's RMS = its peak
    assert report.true_peak_dbtp == pytest.approx(-6.02, abs=0.05)
    assert report.crest_factor_db == pytest.approx(3.01, abs=0.01)
    # Stereo: each side reads -9.03 LUFS, together -6.02, the same as the true peak.
    assert report.plr_db == pytest.approx(0.0, abs=0.15)
    assert len(report.channels) == 2
    assert report.dc_offset == pytest.approx(0.0, abs=1e-4)


def test_noise_has_a_higher_crest_factor_than_a_sine() -> None:
    noisy = analysis.levels(noise(2.0, amplitude=0.1), SR).crest_factor_db
    assert noisy > 9.0


def test_spectrum_finds_the_tone() -> None:
    report = analysis.spectrum(sine(1000.0, 2.0, amplitude=0.5), SR)
    loudest = max(report.bands, key=lambda band: band.level_db)
    assert loudest.center_hz == pytest.approx(1000.0, rel=0.01)
    assert loudest.level_db == pytest.approx(-6.02, abs=0.5)
    assert report.centroid_hz == pytest.approx(1000.0, rel=0.02)
    assert report.energy_distribution["mid"] > 0.99
    assert report.bands[0].center_hz >= 20.0
    assert report.bands[-1].high_hz <= SR / 2


def test_spectrum_tilt_of_white_noise_rises_3_db_per_octave() -> None:
    report = analysis.spectrum(noise(10.0, amplitude=0.1), SR)
    # Equal energy per Hz means each octave band holds twice the energy of the last.
    assert report.tilt_db_per_octave == pytest.approx(3.0, abs=0.3)


def test_clipping_detection() -> None:
    clean = analysis.clipping(sine(100.0, 1.0, amplitude=0.9), SR)
    assert not clean.has_clipping
    assert clean.clip_events == 0

    clipped_audio = np.clip(sine(100.0, 1.0, amplitude=2.0), -1.0, 1.0)
    clipped = analysis.clipping(clipped_audio, SR)
    assert clipped.has_clipping
    # Each half cycle of a 100 Hz wave flattens once: 200 events in a second.
    assert clipped.clip_events == pytest.approx(200, abs=2)
    assert clipped.clipped_samples > 1000
    assert clipped.events[0].start_seconds < 0.01
    assert len(clipped.events) == 50


def test_single_full_scale_samples_are_not_clipping() -> None:
    audio = sine(100.0, 1.0, amplitude=0.5)
    audio[0, 1000] = 1.0
    assert not analysis.clipping(audio, SR).has_clipping


def test_intersample_overs_are_counted() -> None:
    audio = sine(SR / 4, 1.0, amplitude=1.3, phase=math.pi / 4)  # samples at 0.92
    report = analysis.clipping(audio, SR)
    assert not report.has_clipping
    # The crest falls between samples twice per cycle of four samples.
    assert report.intersample_overs == pytest.approx(SR / 2, rel=0.01)


def test_stereo_correlation() -> None:
    mono_like = analysis.stereo(sine(channels=2), SR)
    assert mono_like.is_mono
    assert mono_like.correlation == pytest.approx(1.0)

    tone = sine()[0]
    inverted = analysis.stereo(np.stack([tone, -tone]), SR)
    assert inverted.correlation == pytest.approx(-1.0)
    assert inverted.negative_correlation_ratio == 1.0

    wide = analysis.stereo(noise(2.0, channels=2), SR)
    assert abs(wide.correlation) < 0.05
    assert wide.side_to_mid_db == pytest.approx(0.0, abs=0.2)

    left_heavy = analysis.stereo(np.stack([tone, tone * 0.5]), SR)
    assert left_heavy.balance_db == pytest.approx(6.02, abs=0.01)

    single = analysis.stereo(sine(), SR)
    assert single.channels == 1 and single.is_mono


def test_silence_detection() -> None:
    audio = concat(silence(1.0), sine(440.0, 2.0), silence(0.3), sine(), silence(2.0))
    report = analysis.silence(audio, SR)
    assert not report.is_silent
    assert report.leading_seconds == pytest.approx(1.0, abs=0.01)
    assert report.trailing_seconds == pytest.approx(2.0, abs=0.01)
    # The 0.3 s gap is shorter than the 0.5 s minimum, so only two regions count.
    assert [(round(r.start_seconds, 2), round(r.end_seconds, 2)) for r in report.regions] == [
        (0.0, 1.0),
        (4.3, 6.3),
    ]
    assert analysis.silence(silence(1.0), SR).is_silent


def test_analyze_returns_every_section() -> None:
    report = analysis.analyze(sine(440.0, 4.0, channels=2), SR)
    assert report.duration_seconds == pytest.approx(4.0)
    assert report.loudness.integrated_lufs is not None
    assert report.spectrum.bands
    assert report.stereo.is_mono
    # Serializable as JSON, so it can be cached in the database.
    assert analysis.AnalysisReport.model_validate_json(report.model_dump_json()) == report


def test_waveform_peaks() -> None:
    audio = concat(sine(100.0, 1.0, amplitude=0.5), silence(1.0))
    peaks = waveform.peaks(audio, SR, buckets=100)
    assert peaks.buckets == 100
    assert max(peaks.max[0][:50]) == pytest.approx(0.5, abs=1e-3)
    assert min(peaks.min[0][:50]) == pytest.approx(-0.5, abs=1e-3)
    assert peaks.max[0][50:] == [0.0] * 50
    merged = waveform.downsample(peaks, 10)
    assert merged.buckets == 10
    assert merged.max[0][:5] == [max(peaks.max[0][i * 10 : i * 10 + 10]) for i in range(5)]
    assert waveform.peaks(sine(seconds=0.0001), SR, buckets=100).buckets == 5


def test_masking_flags_tracks_sharing_a_band() -> None:
    bass = analysis.MaskingInput(id=1, name="Bass", audio=sine(100.0, 3.0), sample_rate=SR)
    kick = analysis.MaskingInput(
        id=2, name="Kick", audio=sine(100.0, 3.0, amplitude=0.4), sample_rate=SR
    )
    hats = analysis.MaskingInput(id=3, name="Hats", audio=sine(8000.0, 3.0), sample_rate=SR)
    report = analysis.masking([bass, kick, hats])
    assert len(report.pairs) == 1
    pair = report.pairs[0]
    assert {pair.track_a, pair.track_b} == {1, 2}
    assert pair.time_overlap_ratio == pytest.approx(1.0)
    assert any(band.center_hz == pytest.approx(100.0, rel=0.05) for band in pair.bands)


def test_masking_ignores_tracks_that_never_play_together() -> None:
    first = analysis.MaskingInput(id=1, name="A", audio=sine(100.0, 2.0), sample_rate=SR)
    later = analysis.MaskingInput(
        id=2, name="B", audio=sine(100.0, 2.0), sample_rate=SR, start_offset_seconds=5.0
    )
    assert analysis.masking([first, later]).pairs == []
