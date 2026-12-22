"""Gain, panning, channel conversion, resampling, filters, true peak, and the limiter."""

import math

import numpy as np
import pytest

from app.audio import dsp
from app.audio.types import AudioError, to_db
from tests.audio_signals import SR, level_db, noise, rms_db, sine


def test_gain_scales_by_decibels() -> None:
    assert level_db(dsp.apply_gain(sine(amplitude=0.5), -6.0)) == pytest.approx(-12.02, abs=0.01)
    audio = sine()
    assert dsp.apply_gain(audio, 0.0) is audio


def test_mono_pan_is_constant_power() -> None:
    center = dsp.pan(sine(amplitude=1.0), 0.0)
    assert center.shape[0] == 2
    assert level_db(center[0]) == pytest.approx(-3.01, abs=0.01)
    assert level_db(center[1]) == pytest.approx(-3.01, abs=0.01)
    for position in (-1.0, -0.5, 0.3, 1.0):
        panned = dsp.pan(sine(amplitude=1.0), position)
        power = np.mean(panned[0] ** 2) + np.mean(panned[1] ** 2)
        assert power == pytest.approx(0.5, rel=1e-4)
    hard_left = dsp.pan(sine(amplitude=1.0), -1.0)
    assert np.abs(hard_left[1]).max() < 1e-6


def test_stereo_pan_is_a_balance_control() -> None:
    stereo = sine(amplitude=0.5, channels=2)
    np.testing.assert_array_equal(dsp.pan(stereo, 0.0), stereo)
    right = dsp.pan(stereo, 1.0)
    assert np.abs(right[0]).max() < 1e-6
    np.testing.assert_allclose(right[1], stereo[1], atol=1e-6)


def test_pan_out_of_range_is_rejected() -> None:
    with pytest.raises(AudioError):
        dsp.pan(sine(), 1.5)


def test_channel_conversion() -> None:
    mono = sine()
    assert dsp.to_channels(mono, 2).shape == (2, mono.shape[1])
    stereo = np.stack([sine(amplitude=0.4)[0], sine(amplitude=0.2)[0]])
    np.testing.assert_allclose(dsp.to_channels(stereo, 1)[0], sine(amplitude=0.3)[0], atol=1e-6)


def test_surround_downmix_drops_lfe_and_folds_center() -> None:
    frames = 1000
    surround = np.zeros((6, frames), dtype=np.float32)
    surround[2] = 0.5  # center
    surround[3] = 1.0  # LFE
    stereo = dsp.to_channels(surround, 2)
    assert stereo.shape == (2, frames)
    np.testing.assert_allclose(stereo[0], stereo[1])
    k = 1 / math.sqrt(2)
    assert stereo[0, 0] == pytest.approx(0.5 * k / (1 + 2 * k), rel=1e-5)


@pytest.mark.parametrize(("source", "target"), [(44_100, 48_000), (96_000, 48_000)])
def test_resample_keeps_pitch_and_duration(source: int, target: int) -> None:
    audio = sine(1000.0, 1.0, sample_rate=source)
    out = dsp.resample(audio, source, target)
    assert out.dtype == np.float32
    assert abs(out.shape[1] - target) <= 1
    spectrum = np.abs(np.fft.rfft(out[0] * np.hanning(out.shape[1])))
    peak_hz = np.argmax(spectrum) * target / out.shape[1]
    assert peak_hz == pytest.approx(1000.0, abs=2.0)
    assert level_db(out[:, 1000:-1000]) == pytest.approx(level_db(audio), abs=0.05)


def test_resample_is_deterministic() -> None:
    audio = noise(0.5)
    a = dsp.resample(audio, SR, 44_100)
    b = dsp.resample(audio, SR, 44_100)
    np.testing.assert_array_equal(a, b)


def test_highpass_slope() -> None:
    low = sine(50.0, 2.0, amplitude=0.5)
    passband = sine(5000.0, 2.0, amplitude=0.5)
    steady = slice(SR // 2, None)
    for slope, expected in ((12, -24.0), (24, -48.0)):
        filtered = dsp.butterworth(
            low, SR, kind="highpass", frequency_hz=200.0, slope_db_per_octave=slope
        )
        # Two octaves below the cutoff: about slope * 2 dB down.
        attenuation = rms_db(filtered[:, steady]) - rms_db(low[:, steady])
        assert attenuation == pytest.approx(expected, abs=1.5)
        kept = dsp.butterworth(
            passband, SR, kind="highpass", frequency_hz=200.0, slope_db_per_octave=slope
        )
        assert rms_db(kept[:, steady]) == pytest.approx(rms_db(passband[:, steady]), abs=0.05)


def test_lowpass_is_minus_3_db_at_cutoff() -> None:
    audio = sine(2000.0, 2.0)
    filtered = dsp.butterworth(
        audio, SR, kind="lowpass", frequency_hz=2000.0, slope_db_per_octave=24
    )
    steady = slice(SR // 2, None)
    assert rms_db(filtered[:, steady]) - rms_db(audio[:, steady]) == pytest.approx(-3.01, abs=0.1)


def test_true_peak_catches_inter_sample_peaks() -> None:
    # A sine at a quarter of the sample rate, 45 degrees off, never samples its crest.
    audio = sine(SR / 4, 1.0, amplitude=0.9, phase=math.pi / 4)
    middle = audio[:, SR // 4 : 3 * SR // 4]
    assert level_db(middle) == pytest.approx(to_db(0.9) - 3.01, abs=0.01)
    assert to_db(dsp.true_peak(middle, SR)) == pytest.approx(to_db(0.9), abs=0.15)


def test_true_peak_of_a_plain_sine_matches_sample_peak() -> None:
    audio = sine(997.0, 1.0, amplitude=0.5)
    assert to_db(dsp.true_peak(audio, SR)) == pytest.approx(level_db(audio), abs=0.05)


def test_limiter_holds_the_true_peak_ceiling() -> None:
    audio = noise(5.0, amplitude=0.4, channels=2, seed=3)
    limited = dsp.limit(audio, SR, ceiling_db=-1.0, true_peak_mode=True)
    assert limited.shape == audio.shape
    assert level_db(limited) <= -1.0 + 1e-6
    assert to_db(dsp.true_peak(limited, SR)) <= -0.95
    # The limiter only turns things down: quiet passages keep their level.
    assert rms_db(limited) < rms_db(audio)
    assert rms_db(limited) > rms_db(audio) - 6


def test_limiter_leaves_quiet_audio_untouched() -> None:
    audio = sine(amplitude=0.25)
    np.testing.assert_array_equal(dsp.limit(audio, SR, ceiling_db=-1.0), audio)


def test_limiter_input_gain_makes_it_louder_without_exceeding_ceiling() -> None:
    audio = sine(200.0, 2.0, amplitude=0.25)
    louder = dsp.limit(audio, SR, ceiling_db=-0.3, input_gain_db=12.0)
    assert rms_db(louder) > rms_db(audio) + 6
    assert level_db(louder) <= -0.3 + 1e-6


def test_limiter_is_deterministic() -> None:
    audio = noise(2.0, amplitude=0.6, channels=2, seed=9)
    np.testing.assert_array_equal(dsp.limit(audio, SR), dsp.limit(audio, SR))
