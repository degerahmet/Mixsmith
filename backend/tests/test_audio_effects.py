"""Effect specs, serialization, and what each effect does to test signals."""

import numpy as np
import pytest
from pydantic import ValidationError

from app.audio import analysis
from app.audio.effects import (
    CompressorEffect,
    EQBand,
    GainEffect,
    HighPassEffect,
    LimiterEffect,
    ParametricEQEffect,
    ReverbEffect,
    SaturationEffect,
    apply_chain,
    apply_effect,
    dump_chain,
    parse_chain,
)
from tests.audio_signals import SR, concat, level_db, noise, rms_db, silence, sine

FULL_CHAIN = [
    {"type": "highpass", "frequency_hz": 40, "slope_db_per_octave": 24},
    {"type": "eq", "bands": [{"kind": "low_shelf", "frequency_hz": 120, "gain_db": -2}]},
    {"type": "compressor", "threshold_db": -20, "ratio": 4},
    {"type": "saturation", "drive_db": 6, "mix": 0.3},
    {"type": "reverb", "wet_level": 0.2},
    {"type": "pan", "pan": -0.25},
    {"type": "gain", "gain_db": -1.5},
    {"type": "lowpass", "frequency_hz": 16000},
    {"type": "limiter", "ceiling_db": -1.0},
]


def test_chain_round_trips_through_json() -> None:
    chain = parse_chain(FULL_CHAIN)
    assert [effect.type for effect in chain] == [item["type"] for item in FULL_CHAIN]
    dumped = dump_chain(chain)
    assert parse_chain(dumped) == chain
    # Defaults are filled in, so stored chains are explicit.
    assert dumped[2]["attack_ms"] == 10.0
    assert dumped[0]["enabled"] is True


@pytest.mark.parametrize(
    "bad",
    [
        [{"type": "flanger"}],
        [{"type": "gain", "gain_db": 100}],
        [{"type": "compressor", "ratio": 0.5}],
        [{"type": "highpass", "slope_db_per_octave": 13}],
        [{"type": "gain", "unknown": 1}],
        [{"type": "gain"}] * 33,
    ],
)
def test_invalid_chains_are_rejected(bad: list[dict[str, object]]) -> None:
    with pytest.raises(ValidationError):
        parse_chain(bad)


def test_full_chain_runs_and_is_deterministic() -> None:
    audio = noise(2.0, amplitude=0.2)
    chain = parse_chain(FULL_CHAIN)
    first = apply_chain(chain, audio, SR)
    second = apply_chain(chain, audio, SR)
    assert first.shape == (2, audio.shape[1])  # the pan made it stereo
    assert first.dtype == np.float32
    np.testing.assert_array_equal(first, second)
    assert level_db(first) <= -1.0 + 1e-6


def test_disabled_effects_are_bypassed() -> None:
    audio = sine()
    chain = parse_chain([{"type": "gain", "gain_db": -12, "enabled": False}])
    np.testing.assert_array_equal(apply_chain(chain, audio, SR), audio)


def test_gain_effect() -> None:
    out = apply_effect(GainEffect(gain_db=6.0), sine(amplitude=0.25), SR)
    assert level_db(out) == pytest.approx(20 * np.log10(0.25) + 6.0, abs=0.01)


def test_eq_peak_boosts_its_band_only() -> None:
    eq = ParametricEQEffect(bands=[EQBand(kind="peak", frequency_hz=1000, gain_db=6, q=2)])
    steady = slice(SR // 2, None)
    boosted = apply_effect(eq, sine(1000.0, 2.0, amplitude=0.25), SR)
    assert rms_db(boosted[:, steady]) - rms_db(sine(1000.0, 2.0, amplitude=0.25)[:, steady]) == (
        pytest.approx(6.0, abs=0.3)
    )
    far = apply_effect(eq, sine(100.0, 2.0, amplitude=0.25), SR)
    assert rms_db(far[:, steady]) - rms_db(sine(100.0, 2.0, amplitude=0.25)[:, steady]) == (
        pytest.approx(0.0, abs=0.3)
    )


def test_eq_shelves() -> None:
    eq = ParametricEQEffect(bands=[EQBand(kind="high_shelf", frequency_hz=2000, gain_db=-6)])
    steady = slice(SR // 2, None)
    highs = apply_effect(eq, sine(10_000.0, 2.0), SR)
    assert rms_db(highs[:, steady]) - rms_db(sine(10_000.0, 2.0)[:, steady]) == pytest.approx(
        -6.0, abs=0.5
    )


def test_compressor_reduces_loud_signals_and_mix_blends() -> None:
    loud = sine(200.0, 2.0, amplitude=0.9)
    steady = slice(SR, None)
    compressed = apply_effect(
        CompressorEffect(threshold_db=-20, ratio=8, attack_ms=1, release_ms=50), loud, SR
    )
    reduction = rms_db(loud[:, steady]) - rms_db(compressed[:, steady])
    assert reduction > 10
    half = apply_effect(
        CompressorEffect(threshold_db=-20, ratio=8, attack_ms=1, release_ms=50, mix=0.5), loud, SR
    )
    assert rms_db(compressed[:, steady]) < rms_db(half[:, steady]) < rms_db(loud[:, steady])
    quiet = sine(200.0, 2.0, amplitude=0.01)
    untouched = apply_effect(CompressorEffect(threshold_db=-20, ratio=8), quiet, SR)
    assert rms_db(untouched[:, steady]) == pytest.approx(rms_db(quiet[:, steady]), abs=0.2)


def test_reverb_adds_a_tail() -> None:
    audio = concat(noise(0.5, amplitude=0.3), silence(1.5))
    wet = apply_effect(ReverbEffect(room_size=0.8, wet_level=0.5), audio, SR)
    tail = slice(int(0.6 * SR), int(1.2 * SR))
    assert rms_db(wet[:, tail]) > -60
    assert np.abs(audio[:, tail]).max() == 0


def test_saturation_rounds_off_peaks() -> None:
    audio = sine(200.0, 1.0, amplitude=0.9)
    saturated = apply_effect(SaturationEffect(drive_db=18), audio, SR)
    before = analysis.levels(audio, SR).crest_factor_db
    after = analysis.levels(saturated, SR).crest_factor_db
    assert after < before
    # Quiet material passes at about unity gain.
    quiet = sine(200.0, 1.0, amplitude=0.001)
    assert level_db(apply_effect(SaturationEffect(drive_db=18), quiet, SR)) == pytest.approx(
        level_db(quiet), abs=0.1
    )


def test_limiter_effect() -> None:
    out = apply_effect(LimiterEffect(ceiling_db=-3.0), noise(1.0, amplitude=0.5), SR)
    assert level_db(out) <= -3.0 + 1e-6


def test_highpass_effect_removes_dc() -> None:
    audio = (sine(1000.0, 1.0, amplitude=0.25) + 0.2).astype(np.float32)
    out = apply_effect(HighPassEffect(frequency_hz=30), audio, SR)
    assert abs(float(out[:, SR // 2 :].mean())) < 1e-3
