"""De-esser, gate, delay, and chorus on signals with known answers."""

from pathlib import Path

import numpy as np
import pytest

from app.audio.effects import (
    ChorusEffect,
    DeEsserEffect,
    DelayEffect,
    Effect,
    GateEffect,
    apply_effect,
)
from app.audio.mixer import MasterBus, MixTrack, RenderOptions, render
from tests.audio_signals import SR, concat, impulse, level_db, noise, rms_db, silence, sine

NEW: list[Effect] = [
    DeEsserEffect(threshold_db=-40),
    GateEffect(threshold_db=-20),
    DelayEffect(),
    DelayEffect(ping_pong=True),
    ChorusEffect(),
]


@pytest.mark.parametrize("effect", NEW, ids=lambda e: e.type)
@pytest.mark.parametrize("channels", [1, 2])
def test_output_is_finite_repeatable_and_as_long(effect: Effect, channels: int) -> None:
    audio = noise(1.0, channels=channels)
    source = audio.copy()
    first = apply_effect(effect, audio, SR)
    assert first.dtype == np.float32
    assert first.shape[1] == audio.shape[1]
    assert np.isfinite(first).all()
    np.testing.assert_array_equal(first, apply_effect(effect, audio, SR))
    np.testing.assert_array_equal(audio, source)


@pytest.mark.parametrize("effect", NEW, ids=lambda e: e.type)
@pytest.mark.parametrize("frames", [0, 1, 20, 33])
def test_very_short_audio(effect: Effect, frames: int) -> None:
    audio = np.full((1, frames), 0.5, dtype=np.float32)
    assert apply_effect(effect, audio, SR).shape[1] == frames


def test_deesser_turns_down_loud_highs_only() -> None:
    effect = DeEsserEffect(frequency_hz=5000, threshold_db=-20, ratio=20, max_reduction_db=6)
    steady = slice(SR // 4, SR // 2)
    ess, voice = sine(12_000, amplitude=0.5), sine(300, amplitude=0.5)
    assert rms_db(apply_effect(effect, ess, SR)[:, steady]) - rms_db(ess[:, steady]) == (
        pytest.approx(-6.0, abs=0.4)
    )
    np.testing.assert_allclose(
        apply_effect(effect, voice, SR)[:, steady], voice[:, steady], atol=2e-3
    )
    # Below the threshold the audio is untouched, sample for sample.
    quiet = sine(12_000, amplitude=0.01)
    np.testing.assert_array_equal(apply_effect(effect, quiet, SR), quiet)


def test_deesser_keeps_the_voice_during_an_ess() -> None:
    effect = DeEsserEffect(threshold_db=-30, max_reduction_db=8)
    voice, ess = sine(300, amplitude=0.4), sine(9000, amplitude=0.3)
    change = apply_effect(effect, voice + ess, SR) - (voice + ess)
    spectrum = np.abs(np.fft.rfft(change[0]))
    assert spectrum[9000] > 100 * spectrum[300]


def test_gate_lowers_the_gaps_and_keeps_the_hits() -> None:
    hit, bleed = sine(200, 0.2, amplitude=0.5), sine(200, 0.8, amplitude=0.01)
    audio = concat(bleed, hit, bleed)
    out = apply_effect(GateEffect(threshold_db=-20, reduction_db=30), audio, SR)
    gap = slice(int(0.3 * SR), int(0.6 * SR))
    assert rms_db(out[:, gap]) - rms_db(audio[:, gap]) == pytest.approx(-30.0, abs=0.1)
    # It is fully open when the hit starts, so the attack is intact.
    loud = slice(int(0.8 * SR), int(1.0 * SR))
    np.testing.assert_allclose(out[:, loud], audio[:, loud], atol=2e-3)
    late = slice(int(1.7 * SR), int(1.8 * SR))
    assert rms_db(out[:, late]) - rms_db(audio[:, late]) == pytest.approx(-30.0, abs=0.5)


def test_gate_does_not_chatter_near_the_threshold() -> None:
    # A level that wobbles 3 dB below the threshold, inside the hysteresis.
    t = np.arange(SR) / SR
    wobble = (sine(200, amplitude=0.1)[0] * (1.0 + 0.2 * np.sin(2 * np.pi * 9 * t)))[None]
    audio = concat(sine(200, 0.1, amplitude=0.5), wobble.astype(np.float32))
    out = apply_effect(GateEffect(threshold_db=-19, hysteresis_db=8, hold_ms=0), audio, SR)
    np.testing.assert_allclose(out, audio, atol=1e-6)


def test_delay_places_and_fades_echoes() -> None:
    audio = impulse(1.0, 0.1)
    effect = DelayEffect(
        time_ms=200, feedback=0.5, wet_level=0.5, low_cut_hz=20, high_cut_hz=20_000
    )
    out = apply_effect(effect, audio, SR)[0]
    at = [round(s * SR) for s in (0.1, 0.3, 0.5, 0.7)]
    assert out[at[0]] == pytest.approx(0.5)  # dry is unchanged
    energy = [float(np.sqrt(np.sum(np.square(out[i : i + 200])))) for i in at[1:]]
    assert energy[0] > energy[1] > energy[2] > 0
    assert energy[1] / energy[0] == pytest.approx(0.5, abs=0.12)
    assert np.abs(out[at[1] - 2000 : at[1]]).max() < 1e-3


def test_ping_pong_alternates_sides() -> None:
    out = apply_effect(DelayEffect(time_ms=200, feedback=0.6, ping_pong=True), impulse(1.0, 0), SR)
    assert out.shape[0] == 2
    first, second = slice(round(0.2 * SR), round(0.3 * SR)), slice(round(0.4 * SR), round(0.5 * SR))
    assert np.abs(out[0, first]).max() > 100 * np.abs(out[1, first]).max()
    assert np.abs(out[1, second]).max() > 100 * np.abs(out[0, second]).max()


def test_chorus_width_and_mix() -> None:
    audio = noise(1.0)
    assert apply_effect(ChorusEffect(mix=0), audio, SR) is audio
    assert apply_effect(ChorusEffect(width=0), audio, SR).shape[0] == 1
    wide = apply_effect(ChorusEffect(width=1, mix=0.5), audio, SR)
    assert not np.allclose(wide[0], wide[1])
    # The copy trails by the set delay when nothing drifts.
    copy = apply_effect(ChorusEffect(mix=1, width=0, depth_ms=0, delay_ms=10), audio, SR)
    np.testing.assert_allclose(copy[0, 480:], audio[0, :-480], atol=1e-6)


@pytest.mark.parametrize(
    "effect", [DelayEffect(ping_pong=True, wet_level=0.001), ChorusEffect(mix=0.001)]
)
def test_mono_track_keeps_its_level_when_it_turns_stereo(effect: Effect) -> None:
    source = sine(300, 1.0)
    options = RenderOptions(sample_rate=SR)

    def mixed(effects: tuple[Effect, ...]) -> float:
        track = MixTrack(path=Path("x.wav"), effects=effects)
        return rms_db(render([track], MasterBus(), options, loader=lambda _: (source, SR)))

    assert mixed((effect,)) == pytest.approx(mixed(()), abs=0.05)


def test_echoes_ring_into_the_render_tail() -> None:
    track = MixTrack(path=Path("x.wav"), effects=(DelayEffect(time_ms=300, feedback=0.5),))
    source = concat(noise(0.5), silence(0.01))
    options = RenderOptions(sample_rate=SR, tail_seconds=1.0)
    out = render([track], MasterBus(), options, loader=lambda _: (source, SR))
    assert level_db(out[:, round(0.7 * SR) :]) > -60
