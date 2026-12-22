"""The mastering engine: profiles, chain building, loudness control, and evaluation.

Pure, deterministic computation on buffers and Pydantic models; no database, HTTP, or
language model. The flow is::

    report  = premaster.analyze(audio, rate)
    config  = build_config(report, profile, targets, ...)
    result  = render_master(audio, rate, config)      # bounded loudness control
    checks  = evaluate(report, premaster.analyze(result.audio, rate), result)

``result.config`` holds the exact settings that produced the audio, so rendering it again
with ``adjust_loudness=False`` gives the same samples.

Profiles describe intentions and limits, not fixed chains. Every generated stage carries
a ``reason``, and stages that the source does not need are left out.
"""

import math
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Annotated, Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.audio import analysis, dsp
from app.audio.effects import (
    MAX_CHAIN_LENGTH,
    CompressorEffect,
    Effect,
    EQBand,
    GainEffect,
    HighPassEffect,
    LimiterEffect,
    ParametricEQEffect,
    SaturationEffect,
    StereoWidthEffect,
    apply_effect,
)
from app.audio.premaster import PremasterReport
from app.audio.types import AudioBuffer, AudioError, FloatArray, to_db

SCHEMA_VERSION = 1
LOUDNESS_TOLERANCE_LU = 0.5
MAX_ITERATIONS = 3
# Oversampled estimates differ slightly between filters; less than this is not a failure.
TRUE_PEAK_TOLERANCE_DB = 0.1

ProfileName = Literal[
    "balanced",
    "streaming",
    "dynamic",
    "loud",
    "warm",
    "clean",
    "punchy",
    "cinematic",
    "reference_match",
    "custom",
]
StageName = Literal[
    "input_gain",
    "corrective_eq",
    "dynamics",
    "tonal_enhancement",
    "stereo",
    "final_eq",
    "limiting",
]
Unit = Annotated[float, Field(ge=0.0, le=1.0)]
Bipolar = Annotated[float, Field(ge=-1.0, le=1.0)]


class MasteringCancelledError(Exception):
    """The caller asked for the work to stop."""


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ToneBias(_Model):
    """Preferred tilt in dB, added on top of corrections. Scaled by the intensity."""

    bass_db: float = Field(default=0.0, ge=-6.0, le=6.0)
    low_mid_db: float = Field(default=0.0, ge=-6.0, le=6.0)
    presence_db: float = Field(default=0.0, ge=-6.0, le=6.0)
    air_db: float = Field(default=0.0, ge=-6.0, le=6.0)


class MasteringProfile(_Model):
    """A musical intention and its processing limits."""

    name: str = Field(min_length=1, max_length=60)
    description: str = Field(default="", max_length=400)
    # Where this profile aims. A starting point, not a delivery requirement.
    target_lufs: float = Field(default=-14.0, ge=-30.0, le=-5.0)
    true_peak_ceiling_db: float = Field(default=-1.0, ge=-6.0, le=0.0)
    max_limiter_reduction_db: float = Field(default=4.0, ge=0.0, le=12.0)
    max_eq_db: float = Field(default=2.0, ge=0.0, le=6.0)
    # 0 adds no compressor; 1 allows a ratio of up to 2.5:1.
    compression: Unit = 0.4
    preserve_transients: bool = True
    saturation: Unit = 0.0
    tone: ToneBias = Field(default_factory=ToneBias)
    stereo_width: float = Field(default=1.0, ge=0.5, le=1.3)
    mono_below_hz: float | None = Field(default=None, ge=20.0, le=300.0)
    # Scales every tonal and enhancement decision.
    intensity: Unit = 0.6


PROFILES: dict[str, MasteringProfile] = {
    "balanced": MasteringProfile(
        name="balanced", description="Gentle correction and control. A neutral starting point."
    ),
    "streaming": MasteringProfile(
        name="streaming",
        description="Aims near common playback normalization levels, with safe peaks for "
        "lossy encoding. Services accept other levels too.",
        true_peak_ceiling_db=-1.0,
        max_limiter_reduction_db=3.0,
    ),
    "dynamic": MasteringProfile(
        name="dynamic",
        description="Keeps the mix's own dynamics; accepts a quieter master.",
        target_lufs=-16.0,
        max_limiter_reduction_db=2.0,
        max_eq_db=1.5,
        compression=0.0,
        intensity=0.5,
    ),
    "loud": MasteringProfile(
        name="loud",
        description="Dense and forward. Trades dynamics for level, within limits.",
        target_lufs=-9.5,
        max_limiter_reduction_db=7.0,
        compression=0.8,
        preserve_transients=False,
        saturation=0.3,
        intensity=0.8,
    ),
    "warm": MasteringProfile(
        name="warm",
        description="Fuller low mids, softer top, light saturation.",
        saturation=0.5,
        tone=ToneBias(bass_db=0.8, low_mid_db=0.6, presence_db=-0.8, air_db=-0.5),
    ),
    "clean": MasteringProfile(
        name="clean",
        description="Correction only: no saturation, little compression.",
        compression=0.15,
        tone=ToneBias(low_mid_db=-0.5, air_db=0.5),
        max_limiter_reduction_db=3.0,
    ),
    "punchy": MasteringProfile(
        name="punchy",
        description="Slow attack so drums keep their front edge, with a tight low end.",
        target_lufs=-12.0,
        compression=0.6,
        tone=ToneBias(bass_db=0.8, low_mid_db=-0.8, presence_db=0.4),
        mono_below_hz=100.0,
    ),
    "cinematic": MasteringProfile(
        name="cinematic",
        description="Wide loudness range and a slightly wider image.",
        target_lufs=-18.0,
        max_limiter_reduction_db=2.0,
        compression=0.0,
        tone=ToneBias(bass_db=0.6, air_db=0.6),
        stereo_width=1.1,
    ),
    "reference_match": MasteringProfile(
        name="reference_match",
        description="Moves tone, and optionally loudness, part of the way to a reference.",
        max_eq_db=3.0,
        compression=0.3,
    ),
    "custom": MasteringProfile(
        name="custom", description="Your own settings, starting from neutral.", compression=0.0
    ),
}


class MasteringTargets(_Model):
    # None leaves loudness alone: only the ceiling is enforced.
    integrated_lufs: float | None = Field(default=-14.0, ge=-30.0, le=-5.0)
    true_peak_dbtp: float = Field(default=-1.0, ge=-6.0, le=0.0)
    loudness_tolerance_lu: float = Field(default=LOUDNESS_TOLERANCE_LU, ge=0.1, le=3.0)
    max_limiter_reduction_db: float = Field(default=4.0, ge=0.0, le=12.0)
    # Largest acceptable loss of crest factor before the evaluation warns.
    max_crest_loss_db: float = Field(default=4.0, ge=0.5, le=20.0)


class BasicControls(_Model):
    """Musician-friendly controls. Each maps to profile fields; see docs/mastering-dsp.md."""

    loudness: Bipolar = 0.0
    warmth: Bipolar = 0.0
    brightness: Bipolar = 0.0
    bass: Bipolar = 0.0
    punch: Bipolar = 0.0
    stereo_width: Bipolar = 0.0
    dynamics: Bipolar = 0.0
    intensity: Unit | None = None


class ReferenceOptions(_Model):
    tonal_intensity: Unit = 0.5
    match_loudness: bool = False
    match_dynamics: bool = False
    match_stereo: bool = False
    max_correction_db: float = Field(default=3.0, ge=0.0, le=6.0)


class ChainStage(_Model):
    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12], min_length=1, max_length=40)
    stage: StageName
    effect: Effect
    reason: str = Field(default="", max_length=400)


class MasteringConfig(_Model):
    schema_version: Literal[1] = 1
    profile: str = Field(default="balanced", max_length=60)
    targets: MasteringTargets = Field(default_factory=MasteringTargets)
    chain: list[ChainStage] = Field(default_factory=list, max_length=MAX_CHAIN_LENGTH)

    @model_validator(mode="after")
    def _check_chain(self) -> "MasteringConfig":
        ids = [stage.id for stage in self.chain]
        if len(set(ids)) != len(ids):
            raise ValueError("Effect ids must be unique")
        limiters = [i for i, s in enumerate(self.chain) if s.stage == "limiting"]
        if limiters and limiters != [len(self.chain) - 1]:
            raise ValueError("The final limiter must be the last effect")
        if limiters and not isinstance(self.chain[-1].effect, LimiterEffect):
            raise ValueError("The limiting stage must hold a limiter")
        return self


# Controls


def apply_controls(profile: MasteringProfile, controls: BasicControls) -> MasteringProfile:
    """The profile with the basic controls mixed in. Every control changes real parameters."""

    def clamp(value: float, low: float, high: float) -> float:
        return min(high, max(low, value))

    tone = profile.tone
    data = profile.model_dump()
    data["target_lufs"] = clamp(profile.target_lufs + 4.0 * controls.loudness, -30.0, -5.0)
    data["max_limiter_reduction_db"] = clamp(
        profile.max_limiter_reduction_db + 2.0 * controls.loudness - 2.0 * controls.dynamics,
        0.0,
        12.0,
    )
    data["compression"] = clamp(
        profile.compression - 0.5 * controls.dynamics + 0.2 * max(0.0, controls.punch), 0.0, 1.0
    )
    if controls.punch > 0:
        data["preserve_transients"] = True
    elif controls.punch < 0:
        data["preserve_transients"] = False
    data["saturation"] = clamp(profile.saturation + 0.5 * controls.warmth, 0.0, 1.0)
    data["tone"] = {
        "bass_db": clamp(tone.bass_db + 2.0 * controls.bass, -6.0, 6.0),
        "low_mid_db": clamp(tone.low_mid_db + 1.0 * controls.warmth, -6.0, 6.0),
        "presence_db": clamp(
            tone.presence_db + 1.5 * controls.brightness - 0.8 * controls.warmth, -6.0, 6.0
        ),
        "air_db": clamp(tone.air_db + 2.0 * controls.brightness, -6.0, 6.0),
    }
    data["stereo_width"] = clamp(profile.stereo_width + 0.3 * controls.stereo_width, 0.5, 1.3)
    if controls.intensity is not None:
        data["intensity"] = controls.intensity
    return MasteringProfile.model_validate(data)


# Chain building

# Rough levels of each band against everything else in finished mixes, in dB, and how far
# above them a mix may sit before automatic mastering reacts. Deliberately wide: this only
# catches clear outliers and says nothing about what a song should sound like.
_TYPICAL_BANDS = {
    "sub_bass": -9.0,
    "bass": -3.0,
    "low_mid": -8.0,
    "mid": -7.0,
    "high_mid": -11.0,
    "presence": -17.0,
    "air": -21.0,
}
_TYPICAL_WINDOW_DB = 6.0

_BAND_FILTERS: dict[str, tuple[Literal["peak", "low_shelf", "high_shelf"], float, float]] = {
    "sub_bass": ("low_shelf", 50.0, 0.7),
    "bass": ("peak", 120.0, 0.7),
    "low_mid": ("peak", 350.0, 0.8),
    "mid": ("peak", 1_000.0, 0.6),
    "high_mid": ("peak", 3_500.0, 0.7),
    "presence": ("peak", 8_000.0, 0.8),
    "air": ("high_shelf", 11_000.0, 0.7),
}
_MIN_EQ_DB = 0.3


def _eq(gains: dict[str, float], limit_db: float, sample_rate: int) -> ParametricEQEffect | None:
    bands = []
    for name, gain in gains.items():
        kind, frequency, q = _BAND_FILTERS[name]
        value = round(min(limit_db, max(-limit_db, gain)), 1)
        if abs(value) >= _MIN_EQ_DB and frequency < sample_rate * 0.45:
            bands.append(EQBand(kind=kind, frequency_hz=frequency, gain_db=value, q=q))
    return ParametricEQEffect(bands=bands) if bands else None


def _outliers(report: PremasterReport, intensity: float) -> dict[str, float]:
    gains = {}
    for name, typical in _TYPICAL_BANDS.items():
        band = report.bands.get(name)
        if band is None or band.share <= 0:
            continue
        distance = 10.0 * math.log10(band.share / max(1e-6, 1.0 - band.share)) - typical
        excess = abs(distance) - _TYPICAL_WINDOW_DB
        if excess <= 0:
            continue
        # A missing band is often an arrangement choice, and boosting it mostly raises
        # noise, so only bands that stick out are corrected.
        if distance > 0:
            gains[name] = -0.5 * excess * intensity
    return gains


def _band_list(gains: dict[str, float]) -> str:
    return ", ".join(
        f"{name.replace('_', ' ')} {gain:+.1f} dB"
        for name, gain in gains.items()
        if abs(gain) >= _MIN_EQ_DB
    )


def build_config(
    report: PremasterReport,
    profile: MasteringProfile,
    *,
    targets: MasteringTargets | None = None,
    reference: PremasterReport | None = None,
    reference_options: ReferenceOptions | None = None,
) -> MasteringConfig:
    """Generate a conservative chain for this source. Same input, same chain (and ids)."""
    base = report.base
    options = reference_options or ReferenceOptions()
    if targets is None:
        targets = MasteringTargets(
            integrated_lufs=profile.target_lufs,
            true_peak_dbtp=profile.true_peak_ceiling_db,
            max_limiter_reduction_db=profile.max_limiter_reduction_db,
        )
        if reference is not None and options.match_loudness:
            wanted = reference.base.loudness.integrated_lufs
            if wanted is not None:
                targets.integrated_lufs = min(-5.0, max(-30.0, round(wanted, 1)))
    stages: list[ChainStage] = []

    def add(stage: StageName, effect: Effect, reason: str) -> None:
        stages.append(
            ChainStage(id=f"{stage}-{len(stages) + 1}", stage=stage, effect=effect, reason=reason)
        )

    # 1. Gain staging: only when peaks leave no room for boosts.
    peak = base.levels.true_peak_dbtp
    if peak > -3.0:
        trim = round(-3.0 - peak, 1)
        if trim <= -0.1:
            add(
                "input_gain",
                GainEffect(gain_db=trim),
                f"True peak is {peak:.1f} dBTP; makes room for processing. "
                "The limiter restores the level.",
            )

    # 2. Corrective EQ.
    if abs(base.levels.dc_offset) > 0.002:
        add(
            "corrective_eq",
            HighPassEffect(frequency_hz=20.0, slope_db_per_octave=12),
            "Removes the DC offset. Audible bass is kept.",
        )
    limit_db = profile.max_eq_db
    if reference is not None:
        difference = compare_reference(report, reference)
        gains = {
            item.band: -item.difference_db * options.tonal_intensity
            for item in difference.tonal_differences
        }
        limit_db = min(options.max_correction_db, 6.0)
        reason = "Moves the tonal balance toward the reference: "
    else:
        gains = _outliers(report, profile.intensity)
        reason = "Tames bands that stand far out of the mix: "
    correction = _eq(gains, limit_db, base.sample_rate)
    if correction is not None:
        clipped = {k: min(limit_db, max(-limit_db, v)) for k, v in gains.items()}
        add("corrective_eq", correction, reason + _band_list(clipped))

    # 3. Compression, unless the source is already dense.
    psr = base.levels.psr_db
    dense = psr is not None and psr < 8.0
    amount = profile.compression
    if reference is not None and options.match_dynamics:
        ours, theirs = report.median_crest_factor_db, reference.median_crest_factor_db
        if ours is not None and theirs is not None:
            amount = min(1.0, max(0.0, (ours - theirs) / 6.0))
    loudest = base.loudness.max_short_term_lufs or base.loudness.integrated_lufs
    if amount > 0 and not dense and loudest is not None:
        trimmed = sum(s.effect.gain_db for s in stages if isinstance(s.effect, GainEffect))
        # Above the RMS of loud passages, so only peaks and loud moments are touched.
        threshold = min(0.0, max(-60.0, round(loudest + trimmed + 6.0 - 4.0 * amount, 1)))
        attack = 30.0 if profile.preserve_transients else 10.0
        add(
            "dynamics",
            CompressorEffect(
                threshold_db=threshold,
                ratio=round(1.0 + 1.5 * amount, 2),
                attack_ms=attack,
                release_ms=150.0,
                link_channels=True,
            ),
            f"Evens out the loudest passages. {attack:g} ms attack "
            + ("lets transients through." if profile.preserve_transients else "controls peaks."),
        )

    # 4. Saturation.
    drive = profile.saturation * profile.intensity
    if drive >= 0.05:
        add(
            "tonal_enhancement",
            SaturationEffect(
                drive_db=round(2.0 + 6.0 * drive, 1), mix=round(0.5 * drive, 2), oversampling=4
            ),
            "Adds light harmonics, oversampled to avoid aliasing.",
        )

    # 5. Stereo, for stereo sources only.
    if not base.stereo.is_mono:
        width = profile.stereo_width
        note = ""
        if reference is not None and options.match_stereo and not reference.base.stereo.is_mono:
            delta = reference.base.stereo.side_to_mid_db - base.stereo.side_to_mid_db
            width = min(1.3, max(0.7, 10.0 ** (delta / 40.0)))
            note = " Set halfway to the reference."
        if width > 1.0 and base.stereo.correlation < 0.3:
            width = 1.0  # Already wide: more would risk phase cancellation.
        width = round(width, 2)
        if width != 1.0 or profile.mono_below_hz is not None:
            low = profile.mono_below_hz
            text = f"Side level x{width:g}." if width != 1.0 else ""
            if low is not None:
                text = f"{text} Centers the low end below {low:g} Hz.".strip()
            add("stereo", StereoWidthEffect(width=width, mono_below_hz=low), text + note)

    # 6. Tone preferences of the profile.
    tone = {
        "bass": profile.tone.bass_db * profile.intensity,
        "low_mid": profile.tone.low_mid_db * profile.intensity,
        "presence": profile.tone.presence_db * profile.intensity,
        "air": profile.tone.air_db * profile.intensity,
    }
    final = _eq(tone, max(profile.max_eq_db, 0.0), base.sample_rate)
    if final is not None:
        add("final_eq", final, f"The {profile.name} character: " + _band_list(tone))

    # 7. Final limiter. Its input gain is set by the loudness controller.
    add(
        "limiting",
        LimiterEffect(
            ceiling_db=targets.true_peak_dbtp,
            release_ms=150.0 if profile.preserve_transients else 80.0,
            true_peak=True,
        ),
        "Holds true peaks at the ceiling; its input gain sets the loudness.",
    )
    return MasteringConfig(profile=profile.name, targets=targets, chain=stages)


# Rendering and loudness control


class GainReduction(BaseModel):
    stage_id: str
    type: str
    max_db: float
    # Average over the frames where the processor was working (more than 0.1 dB).
    mean_active_db: float
    active_ratio: float
    # Largest reduction per slice of the track, for drawing.
    history_db: list[float]


class LoudnessStep(BaseModel):
    iteration: int
    limiter_input_gain_db: float
    integrated_lufs: float | None
    true_peak_dbtp: float
    limiter_reduction_db: float


class LoudnessOutcome(BaseModel):
    # on_target | limited_by_constraints | not_requested | not_measurable | not_adjusted
    status: Literal[
        "on_target", "limited_by_constraints", "not_requested", "not_measurable", "not_adjusted"
    ]
    message: str
    steps: list[LoudnessStep]


@dataclass(frozen=True)
class MasterResult:
    audio: AudioBuffer
    # The settings that produced ``audio``, with the limiter gain that was found.
    config: MasteringConfig
    gain_reduction: list[GainReduction]
    loudness: LoudnessOutcome


def _reduction(stage: ChainStage, gain: FloatArray) -> GainReduction:
    reduction = -20.0 * np.log10(np.clip(gain, 1e-6, 1.0))
    active = reduction > 0.1
    pieces = np.array_split(reduction, min(200, max(1, reduction.size)))
    return GainReduction(
        stage_id=stage.id,
        type=stage.effect.type,
        max_db=round(float(reduction.max(initial=0.0)), 2),
        mean_active_db=round(float(reduction[active].mean()), 2) if active.any() else 0.0,
        active_ratio=round(float(active.mean()), 4) if active.size else 0.0,
        history_db=[round(float(piece.max(initial=0.0)), 2) for piece in pieces],
    )


def _run_stages(
    stages: Sequence[ChainStage], audio: AudioBuffer, rate: int, check: Callable[[], None]
) -> tuple[AudioBuffer, list[GainReduction]]:
    meters: list[GainReduction] = []
    for stage in stages:
        check()
        if not stage.effect.enabled:
            continue
        captured: list[FloatArray] = []
        audio = apply_effect(stage.effect, audio, rate, on_gain=captured.append)
        meters.extend(_reduction(stage, gain) for gain in captured)
    return audio, meters


def render_master(
    audio: AudioBuffer,
    sample_rate: int,
    config: MasteringConfig,
    *,
    adjust_loudness: bool = True,
    max_iterations: int = MAX_ITERATIONS,
    check: Callable[[], None] = lambda: None,
) -> MasterResult:
    """Run the chain, then set the final limiter's input gain to reach the target loudness.

    Everything before the limiter runs once and is reused by each iteration. The largest
    gain that keeps limiting within ``max_limiter_reduction_db`` is known in advance (it
    follows from the true peak before the limiter), so the constraint always holds and
    gain can never grow without bound. ``check`` is called between steps; raise
    ``MasteringCancelledError`` from it to stop.
    """
    last = config.chain[-1] if config.chain else None
    has_limiter = last is not None and last.stage == "limiting" and last.effect.enabled
    if not has_limiter or not adjust_loudness or config.targets.integrated_lufs is None:
        out, meters = _run_stages(config.chain, audio, sample_rate, check)
        check()
        if not adjust_loudness:
            outcome = LoudnessOutcome(
                status="not_adjusted", message="Rendered with the saved settings.", steps=[]
            )
        elif config.targets.integrated_lufs is None:
            outcome = LoudnessOutcome(
                status="not_requested", message="No loudness target was set.", steps=[]
            )
        else:
            outcome = LoudnessOutcome(
                status="not_adjusted",
                message="Loudness is only adjusted when the chain ends with an active limiter.",
                steps=[],
            )
        return MasterResult(_finite(out), config, meters, outcome)

    assert last is not None and isinstance(last.effect, LimiterEffect)
    targets = config.targets
    target = targets.integrated_lufs
    assert target is not None
    before, meters = _run_stages(config.chain[:-1], audio, sample_rate, check)
    _finite(before)
    measured = analysis.loudness(before, sample_rate).integrated_lufs
    limiter = last.effect
    ceiling = min(limiter.ceiling_db, targets.true_peak_dbtp)

    if measured is None:
        final = last.model_copy(
            update={"effect": limiter.model_copy(update={"ceiling_db": ceiling})}
        )
        out, limiter_meter = _run_stages([final], before, sample_rate, check)
        return MasterResult(
            _finite(out),
            config.model_copy(update={"chain": [*config.chain[:-1], final]}),
            meters + limiter_meter,
            LoudnessOutcome(
                status="not_measurable",
                message="The audio is too short or quiet to measure loudness.",
                steps=[],
            ),
        )

    peak = to_db(dsp.true_peak(before, sample_rate))
    highest = min(24.0, ceiling - peak + targets.max_limiter_reduction_db)
    gain = max(-24.0, min(highest, target - measured))
    steps: list[LoudnessStep] = []
    best: tuple[float, AudioBuffer, ChainStage, GainReduction] | None = None
    for iteration in range(1, max(1, max_iterations) + 1):
        check()
        effect = limiter.model_copy(
            update={"input_gain_db": round(gain, 3), "ceiling_db": round(ceiling, 3)}
        )
        stage = last.model_copy(update={"effect": effect})
        out, limiter_meters = _run_stages([stage], before, sample_rate, check)
        loud = analysis.loudness(out, sample_rate).integrated_lufs
        true_peak = to_db(dsp.true_peak(out, sample_rate))
        meter = limiter_meters[0]
        steps.append(
            LoudnessStep(
                iteration=iteration,
                limiter_input_gain_db=round(gain, 3),
                integrated_lufs=loud,
                true_peak_dbtp=true_peak,
                limiter_reduction_db=meter.max_db,
            )
        )
        over = true_peak - targets.true_peak_dbtp
        error = target - loud if loud is not None else 0.0
        if over > TRUE_PEAK_TOLERANCE_DB:
            # Fast gain changes can push peaks between samples slightly over.
            ceiling -= over + 0.02
            highest = min(24.0, ceiling - peak + targets.max_limiter_reduction_db)
            gain = min(gain, highest)
            if best is None or iteration < max_iterations:
                best = best or (abs(error) + 100.0, out, stage, meter)
            continue
        if best is None or abs(error) < best[0]:
            best = (abs(error), out, stage, meter)
        if abs(error) <= targets.loudness_tolerance_lu:
            break
        # Limiting returns less loudness than the gain put in, hence the small overshoot.
        following = max(-24.0, min(highest, gain + error * (1.15 if error > 0 else 1.0)))
        if abs(following - gain) < 0.05:
            break
        gain = following
    assert best is not None
    _, out, stage, meter = best
    final_lufs = analysis.loudness(out, sample_rate).integrated_lufs
    gap = target - final_lufs if final_lufs is not None else 0.0
    if abs(gap) <= targets.loudness_tolerance_lu:
        outcome = LoudnessOutcome(
            status="on_target", message=f"Reached {final_lufs:.1f} LUFS.", steps=steps
        )
    else:
        outcome = LoudnessOutcome(
            status="limited_by_constraints",
            message=(
                f"Stopped at {final_lufs:.1f} LUFS, {abs(gap):.1f} LU "
                f"{'below' if gap > 0 else 'above'} the {target:g} LUFS target. Going further "
                f"would need more than {targets.max_limiter_reduction_db:g} dB of limiting. "
                "Allow more limiting (less dynamic), or accept a quieter master."
            ),
            steps=steps,
        )
    return MasterResult(
        _finite(out),
        config.model_copy(update={"chain": [*config.chain[:-1], stage]}),
        [*meters, meter],
        outcome,
    )


def _finite(audio: AudioBuffer) -> AudioBuffer:
    if not np.isfinite(audio).all():
        raise AudioError("Processing produced invalid samples. Check the effect settings.")
    return audio


# Reference comparison


class BandDelta(BaseModel):
    band: str
    # Source minus reference, each relative to its own total: positive means the source
    # has more of this band. Independent of loudness.
    difference_db: float


class ReferenceComparison(BaseModel):
    source_lufs: float | None
    reference_lufs: float | None
    tonal_differences: list[BandDelta]
    # Source minus reference; None when either side could not be measured.
    dynamic_differences: dict[str, float | None]
    stereo_differences: dict[str, float | None]
    true_peak_difference_db: float
    recommendations: list[str]


def _delta(a: float | None, b: float | None) -> float | None:
    return None if a is None or b is None else round(a - b, 2)


def compare_reference(source: PremasterReport, reference: PremasterReport) -> ReferenceComparison:
    tonal = []
    for name in _BAND_FILTERS:
        ours, theirs = source.bands.get(name), reference.bands.get(name)
        # A band with almost no energy says nothing useful about balance.
        if ours is None or theirs is None or min(ours.relative_db, theirs.relative_db) < -60:
            continue
        tonal.append(
            BandDelta(band=name, difference_db=round(ours.relative_db - theirs.relative_db, 2))
        )
    a, b = source.base, reference.base
    both_stereo = not a.stereo.is_mono and not b.stereo.is_mono
    notes = []
    for item in sorted(tonal, key=lambda t: -abs(t.difference_db))[:3]:
        if abs(item.difference_db) >= 2.0:
            notes.append(
                f"Your mix has {abs(item.difference_db):.1f} dB "
                f"{'more' if item.difference_db > 0 else 'less'} "
                f"{item.band.replace('_', ' ')} than the reference."
            )
    loud = _delta(a.loudness.integrated_lufs, b.loudness.integrated_lufs)
    if loud is not None and abs(loud) >= 1.0:
        notes.append(
            f"The reference is {abs(loud):.1f} LU {'louder' if loud < 0 else 'quieter'}. "
            "That is a production choice, not a requirement."
        )
    if abs(source.transient_density - reference.transient_density) > 3.0:
        notes.append("The arrangements differ a lot, so expect only a partial tonal match.")
    return ReferenceComparison(
        source_lufs=a.loudness.integrated_lufs,
        reference_lufs=b.loudness.integrated_lufs,
        tonal_differences=tonal,
        dynamic_differences={
            "loudness_range_lu": _delta(a.loudness.loudness_range_lu, b.loudness.loudness_range_lu),
            "crest_factor_db": _delta(
                source.median_crest_factor_db, reference.median_crest_factor_db
            ),
            "plr_db": _delta(a.levels.plr_db, b.levels.plr_db),
            "transients_per_second": round(
                source.transient_density - reference.transient_density, 2
            ),
        },
        stereo_differences={
            "correlation": _delta(a.stereo.correlation, b.stereo.correlation),
            "side_to_mid_db": _delta(a.stereo.side_to_mid_db, b.stereo.side_to_mid_db)
            if both_stereo
            else None,
        },
        true_peak_difference_db=round(a.levels.true_peak_dbtp - b.levels.true_peak_dbtp, 2),
        recommendations=notes,
    )


# Evaluation

Status = Literal["passed", "warning", "failed", "unavailable"]


class Finding(BaseModel):
    check: str
    status: Status
    message: str
    measured: float | None = None
    limit: float | None = None


class Evaluation(BaseModel):
    # failed if any check failed, warning if any warned, otherwise passed. This is about
    # technical validity; it is not a score of how good the master sounds.
    status: Literal["passed", "warning", "failed"]
    findings: list[Finding]


def evaluate(
    source: PremasterReport,
    master: PremasterReport,
    targets: MasteringTargets,
    gain_reduction: Sequence[GainReduction] = (),
) -> Evaluation:
    """Compare measurements of a rendered file with its source and targets."""
    findings: list[Finding] = []

    def add(
        check: str,
        status: Status,
        message: str,
        measured: float | None = None,
        limit: float | None = None,
    ) -> None:
        findings.append(
            Finding(check=check, status=status, message=message, measured=measured, limit=limit)
        )

    a, b = source.base, master.base
    # ``premaster.analyze`` refuses NaN, empty, and silent audio, so getting here passes.
    add("numerical_validity", "passed", "Every sample is a finite number.")

    peak, ceiling = b.levels.true_peak_dbtp, targets.true_peak_dbtp
    ok = peak <= ceiling + TRUE_PEAK_TOLERANCE_DB
    add(
        "true_peak",
        "passed" if ok else "failed",
        f"True peak is {peak:.2f} dBTP; the ceiling is {ceiling:g} dBTP.",
        round(peak, 2),
        ceiling,
    )

    # Clipping already in the source, turned down by the chain, is not detected here again.
    if b.clipping.has_clipping:
        add(
            "clipping",
            "failed",
            f"{b.clipping.clip_events} runs of full-scale samples were found.",
            b.clipping.clip_events,
            0,
        )
    else:
        add("clipping", "passed", "No clipped samples.", 0, 0)

    lufs, target = b.loudness.integrated_lufs, targets.integrated_lufs
    if target is None:
        add("loudness", "unavailable", "No loudness target was set.", lufs)
    elif lufs is None:
        add("loudness", "unavailable", "The audio is too short or quiet to measure loudness.")
    else:
        near = abs(lufs - target) <= targets.loudness_tolerance_lu + 0.05
        add(
            "loudness",
            "passed" if near else "warning",
            f"Integrated loudness is {lufs:.1f} LUFS; the target is {target:g} LUFS.",
            round(lufs, 2),
            target,
        )

    frames_a = a.duration_seconds
    drift = abs(b.duration_seconds - frames_a)
    add(
        "duration",
        "passed" if drift <= 0.002 else "failed",
        "The length matches the source."
        if drift <= 0.002
        else f"The length differs from the source by {drift:.3f} s.",
        round(b.duration_seconds, 3),
        round(frames_a, 3),
    )
    channels_ok = b.channels == a.channels or b.channels == 2
    add(
        "channels",
        "passed" if channels_ok else "failed",
        f"{b.channels} channel(s); the source has {a.channels}.",
        b.channels,
        a.channels,
    )
    more_silence = b.silence.silent_ratio - a.silence.silent_ratio
    add(
        "unexpected_silence",
        "failed" if more_silence > 0.05 else "passed",
        "The master has silence that the source does not have."
        if more_silence > 0.05
        else "No new silence.",
        round(b.silence.silent_ratio, 4),
        round(a.silence.silent_ratio, 4),
    )

    crest_a, crest_b = source.median_crest_factor_db, master.median_crest_factor_db
    if crest_a is None or crest_b is None:
        add("dynamics", "unavailable", "Crest factor could not be measured.")
    else:
        loss = crest_a - crest_b
        add(
            "dynamics",
            "warning" if loss > targets.max_crest_loss_db else "passed",
            f"Typical crest factor went from {crest_a:.1f} to {crest_b:.1f} dB.",
            round(loss, 2),
            targets.max_crest_loss_db,
        )

    limiter = next((g for g in reversed(gain_reduction) if g.type == "limiter"), None)
    if limiter is None:
        add("limiting", "unavailable", "The chain has no active limiter.")
    else:
        heavy = limiter.max_db > targets.max_limiter_reduction_db + 0.1
        add(
            "limiting",
            "warning" if heavy else "passed",
            f"The limiter reduced peaks by up to {limiter.max_db:.1f} dB.",
            limiter.max_db,
            targets.max_limiter_reduction_db,
        )

    change = compare_reference(master, source).tonal_differences
    largest = max(change, key=lambda item: abs(item.difference_db), default=None)
    if largest is None:
        add("tonal_change", "unavailable", "Band levels could not be compared.")
    else:
        big = abs(largest.difference_db) > 4.0
        add(
            "tonal_change",
            "warning" if big else "passed",
            f"The largest band change is {largest.difference_db:+.1f} dB "
            f"in the {largest.band.replace('_', ' ')}.",
            largest.difference_db,
            4.0,
        )

    if master.mono_sum_change_db is None:
        add("mono_compatibility", "passed", "The master is mono.")
    else:
        before = source.mono_sum_change_db or 0.0
        worse = master.mono_sum_change_db < -4.5 or master.mono_sum_change_db < before - 1.5
        add(
            "mono_compatibility",
            "warning" if worse or b.stereo.correlation < 0 else "passed",
            f"The level changes by {master.mono_sum_change_db:+.1f} dB in mono; "
            f"correlation is {b.stereo.correlation:.2f}.",
            round(master.mono_sum_change_db, 2),
            -4.5,
        )

    statuses = {finding.status for finding in findings}
    overall: Literal["passed", "warning", "failed"] = (
        "failed" if "failed" in statuses else "warning" if "warning" in statuses else "passed"
    )
    return Evaluation(status=overall, findings=findings)


def alignment_offset(source: AudioBuffer, master: AudioBuffer, max_frames: int = 2048) -> int:
    """Frames by which the master lags the source (0 when aligned), by cross-correlation.

    Uses the loudest stretch of up to 2^17 frames, so long files stay cheap.
    """
    frames = min(source.shape[1], master.shape[1])
    size = min(frames, 1 << 17)
    a = source[:, :frames].astype(np.float64).mean(axis=0)
    b = master[:, :frames].astype(np.float64).mean(axis=0)
    starts = range(0, max(1, frames - size + 1), size)
    start = max(starts, key=lambda s: float(np.square(a[s : s + size]).sum()))
    a, b = a[start : start + size], b[start : start + size]
    n = 2 * size
    correlation = np.fft.irfft(np.fft.rfft(b, n) * np.conj(np.fft.rfft(a, n)), n)
    lag = min(max_frames, size - 1)
    window = (
        np.concatenate([correlation[-lag:], correlation[: lag + 1]]) if lag else correlation[:1]
    )
    return int(np.argmax(np.abs(window))) - lag
