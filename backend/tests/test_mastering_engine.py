"""The mastering engine: analysis, new effects, chain building, loudness, evaluation."""

import numpy as np
import pytest
from pydantic import ValidationError
from scipy import signal

from app.audio import analysis, dsp, mastering, premaster
from app.audio.effects import (
    CompressorEffect,
    EQBand,
    GainEffect,
    LimiterEffect,
    ParametricEQEffect,
    SaturationEffect,
    StereoWidthEffect,
    apply_effect,
)
from app.audio.mastering import PROFILES, MasteringConfig, MasteringTargets
from app.audio.types import AudioBuffer, AudioError, to_db
from tests.audio_signals import SR, noise, rms_db, silence, sine


def music(seconds: float = 12.0, *, level: float = 0.2, seed: int = 1) -> AudioBuffer:
    """A mix-like stereo signal: noise bed, kick, hats, and a louder second half."""
    rng = np.random.default_rng(seed)
    frames = round(seconds * SR)
    t = np.arange(frames) / SR
    sos = signal.butter(1, [80, 2_000], btype="band", fs=SR, output="sos")
    common = signal.sosfilt(sos, rng.standard_normal(frames))
    sides = signal.sosfilt(sos, rng.standard_normal((2, frames)))
    kick = np.sin(2 * np.pi * 55 * t) * np.exp(-(t % 0.5) * 18)
    hat = rng.standard_normal(frames) * np.exp(-(t % 0.25) * 80) * 0.2
    shape = np.where(t > seconds / 2, 1.0, 0.6)
    mix = (common * 0.6 + sides * 0.25 + kick * 0.7 + hat) * shape * level
    return np.asarray(mix, dtype=np.float32)


def run(audio: AudioBuffer, profile: str = "balanced", **targets: float | None):  # type: ignore[no-untyped-def]
    report = premaster.analyze(audio, SR)
    config = mastering.build_config(report, PROFILES[profile])
    if targets:
        merged = {**config.targets.model_dump(), **targets}
        config = config.model_copy(update={"targets": MasteringTargets.model_validate(merged)})
    result = mastering.render_master(audio, SR, config)
    after = premaster.analyze(result.audio, SR)
    checks = mastering.evaluate(report, after, result.config.targets, result.gain_reduction)
    return report, result, after, checks


def finding(checks: mastering.Evaluation, name: str) -> mastering.Finding:
    return next(item for item in checks.findings if item.check == name)


# Analysis


def test_k_weighting_agrees_with_pyloudnorm() -> None:
    tone = sine(997.0, 5.0, amplitude=0.1, channels=2)
    power = premaster.k_weighted_power(tone, SR)[5:]
    ours = -0.691 + 10 * np.log10(power.mean())
    assert ours == pytest.approx(-20.0, abs=0.1)  # EBU Tech 3341 style: -20 dBFS stereo sine
    assert ours == pytest.approx(analysis.loudness(tone, SR).integrated_lufs, abs=0.1)


@pytest.mark.parametrize(
    ("frequency", "band"),
    [
        (40, "sub_bass"),
        (120, "bass"),
        (350, "low_mid"),
        (1000, "mid"),
        (4000, "high_mid"),
        (8000, "presence"),
        (14000, "air"),
    ],
)
def test_a_tone_lands_in_its_band(frequency: float, band: str) -> None:
    measured = premaster.bands(sine(frequency, 2.0), SR)[band]
    assert measured is not None
    assert measured.share > 0.95


def test_bands_above_nyquist_are_unavailable() -> None:
    low_rate = noise(2.0, sample_rate=16_000)
    assert premaster.bands(low_rate, 16_000)["air"] is None


def test_sections_and_timeline_follow_the_track() -> None:
    report = premaster.analyze(music(), SR)
    sections = {s.kind: s for s in report.sections}
    assert sections["quietest"].end_seconds <= 6.5
    assert sections["loudest"].start_seconds >= 5.0
    assert report.timeline[0].time_seconds == 3.0
    assert report.transient_density > 1.0


def test_mono_compatibility_measures_cancellation() -> None:
    tone = sine(440, 4.0)[0]
    report = premaster.analyze(np.stack([tone, -0.9 * tone]), SR)
    assert report.mono_sum_change_db is not None and report.mono_sum_change_db < -15
    assert any("out of phase" in w for w in report.warnings)


@pytest.mark.parametrize("bad", [np.nan, np.inf])
def test_invalid_samples_are_refused(bad: float) -> None:
    audio = music(1.0)
    audio[0, 100] = bad
    with pytest.raises(AudioError, match="invalid samples"):
        premaster.analyze(audio, SR)


def test_silent_empty_and_surround_audio_is_refused() -> None:
    for audio in (silence(1.0), np.zeros((2, 0), np.float32), noise(1.0, channels=6)):
        with pytest.raises(AudioError):
            premaster.analyze(audio, SR)


def test_clipped_source_gets_a_warning() -> None:
    report = premaster.analyze(np.clip(music(level=2.0), -1, 1), SR)
    assert any("clipped" in w for w in report.warnings)


# Processors


def test_stereo_width_keeps_the_mono_sum_and_never_widens_mono() -> None:
    audio = music(2.0)
    wide = dsp.stereo_width(audio, SR, width=1.3, mono_below_hz=120)
    np.testing.assert_allclose(wide.mean(axis=0), audio.mean(axis=0), atol=1e-6)
    mono = sine()
    assert dsp.stereo_width(mono, SR, width=2.0) is mono
    np.testing.assert_allclose(*dsp.stereo_width(audio, SR, width=0.0), atol=1e-7)


def test_mono_below_centers_only_the_low_end() -> None:
    low, high = sine(40, 2.0)[0], sine(2000, 2.0)[0]
    audio = np.stack([low + high, -low - high]).astype(np.float32)
    out = apply_effect(StereoWidthEffect(mono_below_hz=150), audio, SR)
    spectrum = np.abs(np.fft.rfft((out[0] - out[1]) / 2)) / out.shape[1] * 2
    assert spectrum[80] < 0.02  # 40 Hz side is gone
    assert spectrum[4000] == pytest.approx(0.5, abs=0.02)


def test_oversampled_saturation_reduces_aliasing() -> None:
    tone = sine(9_000, 1.0, amplitude=0.9)

    def alias(oversampling: int) -> float:
        effect = SaturationEffect(drive_db=12, oversampling=oversampling)  # type: ignore[arg-type]
        spectrum = np.abs(np.fft.rfft(apply_effect(effect, tone, SR)[0]))
        return float(spectrum[3_000])  # the 5th harmonic, 45 kHz, folds down to 3 kHz

    assert alias(4) < alias(1) / 10


def test_saturation_has_no_seams_between_chunks(monkeypatch: pytest.MonkeyPatch) -> None:
    audio = noise(2.0, channels=2)
    whole = dsp.saturate(audio, SR, drive_db=6)
    monkeypatch.setattr(dsp, "_CHUNK_FRAMES", 1 << 13)
    np.testing.assert_allclose(dsp.saturate(audio, SR, drive_db=6), whole, atol=1e-6)


def test_linked_compressor_keeps_the_stereo_image() -> None:
    tone = sine(500, 1.0, amplitude=0.8)[0]
    audio = np.stack([tone, tone * 0.25])
    out = apply_effect(CompressorEffect(threshold_db=-20, ratio=4, link_channels=True), audio, SR)
    np.testing.assert_allclose(out[1], out[0] * 0.25, atol=1e-6)
    assert rms_db(out[:, SR // 2 :]) < rms_db(audio[:, SR // 2 :]) - 6


def test_limiter_reports_its_gain() -> None:
    seen: list[np.ndarray] = []
    effect = LimiterEffect(ceiling_db=-6)
    apply_effect(effect, sine(200, 1.0, amplitude=1.0), SR, on_gain=seen.append)
    assert -20 * np.log10(seen[0].min()) == pytest.approx(6.0, abs=0.2)


# Chain building


def test_every_profile_produces_a_valid_serializable_chain() -> None:
    report = premaster.analyze(music(), SR)
    for profile in PROFILES.values():
        config = mastering.build_config(report, profile)
        assert config.chain[-1].stage == "limiting"
        assert all(stage.reason for stage in config.chain)
        assert MasteringConfig.model_validate_json(config.model_dump_json()) == config


def test_chain_adapts_to_the_source() -> None:
    neutral = PROFILES["balanced"]
    bassy = music() + sine(100, 12.0, amplitude=0.6, channels=2)
    config = mastering.build_config(premaster.analyze(bassy, SR), neutral)
    bands = [
        band
        for stage in config.chain
        if stage.stage == "corrective_eq" and isinstance(stage.effect, ParametricEQEffect)
        for band in stage.effect.bands
    ]
    assert any(band.frequency_hz == 120 and band.gain_db < 0 for band in bands)
    assert all(abs(band.gain_db) <= neutral.max_eq_db for band in bands)


def test_dense_and_mono_sources_skip_stages() -> None:
    squashed = np.clip(music(level=3.0), -0.7, 0.7)
    dense = mastering.build_config(premaster.analyze(squashed, SR), PROFILES["loud"])
    assert "dynamics" not in [stage.stage for stage in dense.chain]
    mono = mastering.build_config(premaster.analyze(music()[:1], SR), PROFILES["cinematic"])
    assert "stereo" not in [stage.stage for stage in mono.chain]


def test_controls_change_real_parameters() -> None:
    base = PROFILES["balanced"]
    up = mastering.apply_controls(
        base,
        mastering.BasicControls(
            loudness=1, warmth=1, brightness=1, bass=1, stereo_width=1, dynamics=-1, intensity=1
        ),
    )
    assert up.target_lufs > base.target_lufs
    assert up.saturation > base.saturation
    assert up.tone.air_db > base.tone.air_db and up.tone.bass_db > base.tone.bass_db
    assert up.stereo_width > base.stereo_width and up.compression > base.compression
    assert mastering.apply_controls(base, mastering.BasicControls()) == base


def test_config_rejects_duplicate_ids_and_misplaced_limiters() -> None:
    config = mastering.build_config(premaster.analyze(music(), SR), PROFILES["warm"])
    data = config.model_dump()
    with pytest.raises(ValidationError, match="unique"):
        MasteringConfig.model_validate({**data, "chain": [data["chain"][0]] * 2})
    with pytest.raises(ValidationError, match="last"):
        MasteringConfig.model_validate({**data, "chain": data["chain"][::-1]})


# Loudness control and rendering


def test_quiet_mix_reaches_the_target_under_the_ceiling() -> None:
    _, result, after, checks = run(music(level=0.05), integrated_lufs=-16.0)
    assert result.loudness.status == "on_target"
    assert after.base.loudness.integrated_lufs == pytest.approx(-16.0, abs=0.5)
    assert after.base.levels.true_peak_dbtp <= -1.0 + mastering.TRUE_PEAK_TOLERANCE_DB
    assert checks.status != "failed"


def test_true_peak_holds_with_an_independent_measurement() -> None:
    _, result, _, _ = run(music(), "loud")
    # 16x FFT interpolation, unlike the engine's 4x polyphase filter.
    dense = signal.resample(result.audio[:, : SR * 4].astype(np.float64), SR * 4 * 16, axis=1)
    middle = dense[:, SR:-SR]
    assert to_db(float(np.abs(middle).max())) <= -1.0 + 0.3


def test_unreachable_target_stops_and_explains() -> None:
    _, result, after, checks = run(music(), integrated_lufs=-5.0, max_limiter_reduction_db=2.0)
    assert result.loudness.status == "limited_by_constraints"
    assert "more than 2 dB of limiting" in result.loudness.message
    assert len(result.loudness.steps) <= mastering.MAX_ITERATIONS
    assert result.gain_reduction[-1].max_db <= 2.1
    assert finding(checks, "loudness").status == "warning"
    assert after.base.levels.true_peak_dbtp <= -0.9


def test_already_loud_source_is_turned_down_not_crushed() -> None:
    loud = dsp.limit(music(level=1.0), SR, input_gain_db=12)
    _, result, after, _ = run(loud)
    assert after.base.loudness.integrated_lufs == pytest.approx(-14.0, abs=0.6)
    assert result.gain_reduction[-1].max_db < 1.0


def test_no_loudness_target_only_enforces_the_ceiling() -> None:
    _, result, after, checks = run(music(level=0.05), integrated_lufs=None)
    assert result.loudness.status == "not_requested"
    assert finding(checks, "loudness").status == "unavailable"
    assert after.base.levels.true_peak_dbtp < -1.0


def test_saved_config_renders_the_same_samples() -> None:
    audio = music()
    original = audio.copy()
    _, result, _, _ = run(audio, "warm")
    restored = MasteringConfig.model_validate_json(result.config.model_dump_json())
    again = mastering.render_master(audio, SR, restored, adjust_loudness=False)
    np.testing.assert_array_equal(again.audio, result.audio)
    np.testing.assert_array_equal(audio, original)


@pytest.mark.parametrize("profile", ["loud", "cinematic"])
def test_master_stays_aligned_and_keeps_its_length(profile: str) -> None:
    audio = music()
    _, result, _, checks = run(audio, profile)
    assert result.audio.shape == audio.shape
    assert mastering.alignment_offset(audio, result.audio) == 0
    assert finding(checks, "duration").status == "passed"


def test_mono_source_stays_mono() -> None:
    _, result, _, checks = run(music()[:1], "cinematic")
    assert result.audio.shape[0] == 1
    assert finding(checks, "channels").status == "passed"


def test_bypass_and_order_matter() -> None:
    audio = music(4.0)
    chain = [
        mastering.ChainStage(id="g", stage="input_gain", effect=GainEffect(gain_db=6)),
        mastering.ChainStage(
            id="c", stage="dynamics", effect=CompressorEffect(threshold_db=-20, ratio=4)
        ),
    ]
    forward = mastering.render_master(audio, SR, MasteringConfig(chain=chain)).audio
    backward = mastering.render_master(audio, SR, MasteringConfig(chain=chain[::-1])).audio
    assert not np.allclose(forward, backward)
    off = [
        stage.model_copy(update={"effect": stage.effect.model_copy(update={"enabled": False})})
        for stage in chain
    ]
    bypassed = mastering.render_master(audio, SR, MasteringConfig(chain=off)).audio
    np.testing.assert_array_equal(bypassed, audio)


def test_cancellation_stops_between_steps() -> None:
    audio = music(4.0)
    config = mastering.build_config(premaster.analyze(audio, SR), PROFILES["warm"])
    calls = 0

    def check() -> None:
        nonlocal calls
        calls += 1
        if calls == 3:
            raise mastering.MasteringCancelledError

    with pytest.raises(mastering.MasteringCancelledError):
        mastering.render_master(audio, SR, config, check=check)
    assert calls == 3


# Evaluation


def test_evaluation_fails_broken_masters() -> None:
    audio = music()
    source = premaster.analyze(audio, SR)
    targets = MasteringTargets()
    clipped = premaster.analyze(np.clip(audio * 8, -1, 1), SR)
    checks = mastering.evaluate(source, clipped, targets)
    assert checks.status == "failed"
    assert {f.check for f in checks.findings if f.status == "failed"} >= {"true_peak", "clipping"}

    gap = audio.copy()
    gap[:, SR * 4 : SR * 7] = 0
    checks = mastering.evaluate(source, premaster.analyze(gap, SR), targets)
    assert finding(checks, "unexpected_silence").status == "failed"

    short = premaster.analyze(audio[:, : SR * 10], SR)
    assert finding(mastering.evaluate(source, short, targets), "duration").status == "failed"
    assert finding(mastering.evaluate(source, short, targets), "limiting").status == "unavailable"


# Reference


def test_reference_comparison_ignores_loudness() -> None:
    audio = music()
    same = mastering.compare_reference(
        premaster.analyze(audio, SR), premaster.analyze(audio * np.float32(0.25), SR)
    )
    assert all(abs(item.difference_db) < 0.05 for item in same.tonal_differences)
    assert same.source_lufs is not None and same.reference_lufs is not None
    assert same.source_lufs - same.reference_lufs == pytest.approx(12.04, abs=0.1)


def test_reference_match_moves_tone_toward_the_reference() -> None:
    audio = music()
    dark = apply_effect(
        ParametricEQEffect(bands=[EQBand(kind="high_shelf", frequency_hz=3000, gain_db=-6)]),
        audio,
        SR,
    )
    source, reference = premaster.analyze(dark, SR), premaster.analyze(audio, SR)

    def distance(options: mastering.ReferenceOptions) -> float:
        config = mastering.build_config(
            source, PROFILES["reference_match"], reference=reference, reference_options=options
        )
        out = mastering.render_master(dark, SR, config).audio
        compared = mastering.compare_reference(premaster.analyze(out, SR), reference)
        return sum(abs(item.difference_db) for item in compared.tonal_differences)

    off = distance(mastering.ReferenceOptions(tonal_intensity=0))
    assert distance(mastering.ReferenceOptions(tonal_intensity=1.0)) < off * 0.8


def test_slices_follow_peaks_and_correlation_over_time() -> None:
    t = np.arange(4 * SR) / SR
    tone = 0.25 * np.sin(2 * np.pi * 440 * t)
    audio = np.stack([tone, tone]).astype(np.float32)
    audio[1, 2 * SR :] *= -1
    audio[:, 3 * SR :] *= 2
    slices = premaster.analyze(audio, SR).slices
    assert len(slices) == 40
    assert slices[5].correlation == 1.0 and slices[25].correlation == -1.0
    assert slices[5].true_peak_dbtp == pytest.approx(-12.04, abs=0.1)
    assert slices[35].true_peak_dbtp == pytest.approx(-6.02, abs=0.1)
    mono = premaster.analyze(audio[:1], SR).slices
    assert all(s.correlation is None for s in mono)
