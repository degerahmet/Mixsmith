"""Serializable effects and ordered effect chains.

An effect is a small Pydantic model with a ``type`` tag, so a whole chain round-trips
through JSON (the database, project files, the REST API, and later MCP tools) and is
validated on the way in. ``apply_chain`` runs a chain in order on a buffer.

Pedalboard (Spotify) supplies the EQ, compressor, reverb, and saturation. Filters are
exact Butterworth designs from SciPy; gain, pan, and the limiter are NumPy. Plugins are
created fresh for every call, so no state leaks between renders and output is repeatable.
"""

from collections.abc import Callable, Sequence
from typing import Annotated, Literal

import numpy as np
import pedalboard
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from app.audio import dsp
from app.audio.types import AudioBuffer, FloatArray, as_buffer, db_to_gain

MAX_CHAIN_LENGTH = 32
MAX_EQ_BANDS = 12

Frequency = Annotated[float, Field(ge=10.0, le=24_000.0)]
Slope = Literal[6, 12, 18, 24, 36, 48]
Mix = Annotated[float, Field(ge=0.0, le=1.0)]


class EffectBase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # A bypassed effect stays in the chain with its settings but does not process audio.
    enabled: bool = Field(default=True, description="False bypasses the effect but keeps it")


class GainEffect(EffectBase):
    type: Literal["gain"] = "gain"
    gain_db: float = Field(default=0.0, ge=-96.0, le=24.0)


class PanEffect(EffectBase):
    """Pan to stereo; see ``dsp.pan`` for the pan law."""

    type: Literal["pan"] = "pan"
    pan: float = Field(default=0.0, ge=-1.0, le=1.0)


class HighPassEffect(EffectBase):
    type: Literal["highpass"] = "highpass"
    frequency_hz: Frequency = 80.0
    slope_db_per_octave: Slope = 12


class LowPassEffect(EffectBase):
    type: Literal["lowpass"] = "lowpass"
    frequency_hz: Frequency = 18_000.0
    slope_db_per_octave: Slope = 12


class EQBand(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["peak", "low_shelf", "high_shelf"] = Field(
        default="peak", description="Bell (peak) or shelf filter"
    )
    frequency_hz: Frequency = Field(
        default=1_000.0, description="Center (peak) or corner (shelf) frequency in Hz"
    )
    gain_db: float = Field(
        default=0.0, ge=-24.0, le=24.0, description="Boost (positive) or cut (negative) in dB"
    )
    q: float = Field(
        default=0.7071, ge=0.1, le=18.0, description="Bandwidth: higher is narrower (0.7 is broad)"
    )
    enabled: bool = True


class ParametricEQEffect(EffectBase):
    type: Literal["eq"] = "eq"
    bands: list[EQBand] = Field(
        default_factory=list, max_length=MAX_EQ_BANDS, description="EQ bands, applied in order"
    )


class CompressorEffect(EffectBase):
    type: Literal["compressor"] = "compressor"
    threshold_db: float = Field(
        default=-18.0, ge=-60.0, le=0.0, description="Level above which gain is reduced, dBFS"
    )
    ratio: float = Field(
        default=3.0, ge=1.0, le=30.0, description="Compression ratio, e.g. 4 = 4:1"
    )
    attack_ms: float = Field(default=10.0, ge=0.1, le=500.0, description="Attack time in ms")
    release_ms: float = Field(default=100.0, ge=1.0, le=5_000.0, description="Release time in ms")
    makeup_gain_db: float = Field(
        default=0.0, ge=-24.0, le=24.0, description="Gain added after compression, dB"
    )
    # Parallel compression: 0 is the dry signal, 1 is fully compressed.
    mix: Mix = Field(default=1.0, description="Parallel blend: 0 dry, 1 fully compressed")
    # Pedalboard compresses each channel on its own, which moves the stereo image when one
    # side is louder. Linked mode applies one gain, driven by the louder side, to both.
    link_channels: bool = Field(default=False, description="Same gain on left and right")


class LimiterEffect(EffectBase):
    """Look-ahead brickwall limiter; see ``dsp.limit``."""

    type: Literal["limiter"] = "limiter"
    ceiling_db: float = Field(
        default=-1.0, ge=-24.0, le=0.0, description="Maximum output peak (dBTP with true_peak)"
    )
    # Drive into the limiter. Raising it makes the result louder, up to the ceiling.
    input_gain_db: float = Field(
        default=0.0, ge=-24.0, le=24.0, description="Drive into the limiter; raise to get louder"
    )
    release_ms: float = Field(default=100.0, ge=1.0, le=2_000.0, description="Release time in ms")
    lookahead_ms: float = Field(default=5.0, ge=0.5, le=20.0, description="Look-ahead in ms")
    true_peak: bool = Field(default=True, description="Limit oversampled (true) peaks")


class ReverbEffect(EffectBase):
    type: Literal["reverb"] = "reverb"
    room_size: Mix = Field(default=0.5, description="0 small room to 1 large hall")
    damping: Mix = Field(default=0.5, description="High-frequency damping of the tail")
    wet_level: Mix = Field(default=0.25, description="Reverb level, 0 to 1")
    dry_level: Mix = Field(default=0.8, description="Direct signal level, 0 to 1")
    width: Mix = Field(default=1.0, description="Stereo width of the tail, 0 to 1")


class SaturationEffect(EffectBase):
    """Soft tanh saturation (Pedalboard's Distortion), level-matched for quiet signals.

    The driven signal is divided by the drive, so low-level material passes at unity gain
    and only peaks are rounded off. ``mix`` blends it with the dry signal.
    """

    type: Literal["saturation"] = "saturation"
    drive_db: float = Field(default=6.0, ge=0.0, le=48.0)
    mix: Mix = 1.0
    output_gain_db: float = Field(default=0.0, ge=-24.0, le=24.0)
    # 1 keeps the original, cheaper processing. Mastering uses 4 to avoid aliasing.
    oversampling: Literal[1, 2, 4] = Field(
        default=1, description="Oversampling factor; higher reduces aliasing"
    )


class StereoWidthEffect(EffectBase):
    """Mid/side width. Mono input passes unchanged; see ``dsp.stereo_width``."""

    type: Literal["stereo_width"] = "stereo_width"
    width: float = Field(default=1.0, ge=0.0, le=2.0, description="0 mono, 1 unchanged, 2 widest")
    mono_below_hz: float | None = Field(
        default=None, ge=20.0, le=500.0, description="Center everything below this frequency"
    )


Effect = Annotated[
    GainEffect
    | PanEffect
    | HighPassEffect
    | LowPassEffect
    | ParametricEQEffect
    | CompressorEffect
    | LimiterEffect
    | ReverbEffect
    | SaturationEffect
    | StereoWidthEffect,
    Field(discriminator="type"),
]
EffectChain = Annotated[list[Effect], Field(max_length=MAX_CHAIN_LENGTH)]

_chain_adapter: TypeAdapter[list[Effect]] = TypeAdapter(EffectChain)


def parse_chain(data: object) -> list[Effect]:
    """Validate a chain loaded from JSON. Raises pydantic.ValidationError if invalid."""
    return _chain_adapter.validate_python(data or [])


def dump_chain(chain: Sequence[Effect]) -> list[dict[str, object]]:
    return [effect.model_dump(mode="json") for effect in chain]


def apply_chain(chain: Sequence[Effect], audio: AudioBuffer, sample_rate: int) -> AudioBuffer:
    """Run every enabled effect in order. Mono input stays mono unless a pan makes it stereo."""
    for effect in chain:
        if effect.enabled:
            audio = apply_effect(effect, audio, sample_rate)
    return audio


def _run(plugin: pedalboard.Plugin, audio: AudioBuffer, sample_rate: int) -> AudioBuffer:
    return as_buffer(plugin(audio, sample_rate, reset=True))


def _blend(dry: AudioBuffer, wet: AudioBuffer, mix: float) -> AudioBuffer:
    if mix >= 1.0:
        return wet
    return as_buffer(dry * np.float32(1.0 - mix) + wet * np.float32(mix))


def apply_effect(
    effect: Effect,
    audio: AudioBuffer,
    sample_rate: int,
    *,
    on_gain: Callable[[FloatArray], None] | None = None,
) -> AudioBuffer:
    """Apply one effect, ignoring its ``enabled`` flag.

    ``on_gain`` receives the per-frame gain of a limiter or a linked compressor.
    """
    match effect:
        case GainEffect():
            return dsp.apply_gain(audio, effect.gain_db)
        case PanEffect():
            return dsp.pan(audio, effect.pan)
        case HighPassEffect() | LowPassEffect():
            return dsp.butterworth(
                audio,
                sample_rate,
                kind=effect.type,
                frequency_hz=effect.frequency_hz,
                slope_db_per_octave=effect.slope_db_per_octave,
            )
        case ParametricEQEffect():
            nyquist = sample_rate / 2.0
            plugins: list[pedalboard.Plugin] = []
            for band in effect.bands:
                if not band.enabled or band.gain_db == 0:
                    continue
                # Keep the band below Nyquist so the filter design stays stable.
                frequency = min(band.frequency_hz, nyquist * 0.95)
                filter_class = {
                    "peak": pedalboard.PeakFilter,
                    "low_shelf": pedalboard.LowShelfFilter,
                    "high_shelf": pedalboard.HighShelfFilter,
                }[band.kind]
                plugins.append(
                    filter_class(cutoff_frequency_hz=frequency, gain_db=band.gain_db, q=band.q)
                )
            for plugin in plugins:
                audio = _run(plugin, audio, sample_rate)
            return audio
        case CompressorEffect():
            compressor = pedalboard.Compressor(
                threshold_db=effect.threshold_db,
                ratio=effect.ratio,
                attack_ms=effect.attack_ms,
                release_ms=effect.release_ms,
            )
            if effect.link_channels:
                # The floor keeps the detector defined in silence, so the gain is too.
                detector = np.maximum(np.abs(audio).max(axis=0, keepdims=True), np.float32(1e-6))
                gain = _run(compressor, detector, sample_rate) / detector
                if on_gain is not None:
                    on_gain(gain[0].astype(np.float64))
                compressed = as_buffer(audio * gain)
            else:
                compressed = _run(compressor, audio, sample_rate)
            wet = dsp.apply_gain(compressed, effect.makeup_gain_db)
            return _blend(audio, wet, effect.mix)
        case LimiterEffect():
            return dsp.limit(
                audio,
                sample_rate,
                ceiling_db=effect.ceiling_db,
                input_gain_db=effect.input_gain_db,
                release_ms=effect.release_ms,
                lookahead_ms=effect.lookahead_ms,
                true_peak_mode=effect.true_peak,
                on_gain=on_gain,
            )
        case ReverbEffect():
            reverb = pedalboard.Reverb(
                room_size=effect.room_size,
                damping=effect.damping,
                wet_level=effect.wet_level,
                dry_level=effect.dry_level,
                width=effect.width,
            )
            return _run(reverb, audio, sample_rate)
        case SaturationEffect():
            if effect.oversampling > 1:
                wet = dsp.saturate(
                    audio, sample_rate, drive_db=effect.drive_db, oversampling=effect.oversampling
                )
            else:
                drive = db_to_gain(effect.drive_db)
                driven = _run(pedalboard.Distortion(drive_db=effect.drive_db), audio, sample_rate)
                wet = as_buffer(driven / np.float32(drive))
            return dsp.apply_gain(_blend(audio, wet, effect.mix), effect.output_gain_db)
        case StereoWidthEffect():
            return dsp.stereo_width(
                audio, sample_rate, width=effect.width, mono_below_hz=effect.mono_below_hz
            )
    raise TypeError(f"Unknown effect {effect!r}")  # pragma: no cover
