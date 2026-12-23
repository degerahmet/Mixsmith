"""Serializable effects and ordered effect chains.

An effect is a small Pydantic model with a ``type`` tag, so a whole chain round-trips
through JSON (the database, project files, the REST API, and later MCP tools) and is
validated on the way in. ``apply_chain`` runs a chain in order on a buffer.

Pedalboard (Spotify) supplies the EQ, compressor, reverb, and saturation. Filters are
exact Butterworth designs from SciPy; everything else is NumPy and SciPy. Plugins are
created fresh for every call, so no state leaks between renders and output is repeatable.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Annotated, Any, Literal

import numpy as np
import pedalboard
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from app.audio import dsp, dynamics, modulation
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


class DeEsserEffect(EffectBase):
    """Turns down the high band only while it is loud; see ``dynamics.deess``."""

    type: Literal["deesser"] = "deesser"
    frequency_hz: float = Field(
        default=5_500.0, ge=2_000.0, le=12_000.0, description="Works on everything above this, Hz"
    )
    threshold_db: float = Field(
        default=-30.0, ge=-80.0, le=0.0, description="Peak level of the high band to react to, dBFS"
    )
    ratio: float = Field(default=4.0, ge=1.0, le=20.0, description="Strength above the threshold")
    max_reduction_db: float = Field(
        default=8.0, ge=0.0, le=24.0, description="Never turn the band down by more than this, dB"
    )
    attack_ms: float = Field(default=1.0, ge=0.1, le=50.0, description="Attack time in ms")
    release_ms: float = Field(default=60.0, ge=5.0, le=500.0, description="Release time in ms")


class GateEffect(EffectBase):
    """Turns the signal down while it is quiet; see ``dynamics.gate``."""

    type: Literal["gate"] = "gate"
    threshold_db: float = Field(
        default=-45.0, ge=-90.0, le=0.0, description="Opens at this peak level, dBFS"
    )
    hysteresis_db: float = Field(
        default=6.0, ge=0.0, le=24.0, description="Closes this far below the threshold, dB"
    )
    reduction_db: float = Field(
        default=24.0, ge=0.0, le=90.0, description="How far to turn down while closed, dB"
    )
    attack_ms: float = Field(default=2.0, ge=0.1, le=100.0, description="Opening time in ms")
    hold_ms: float = Field(
        default=60.0, ge=0.0, le=1_000.0, description="Stays open this long after the sound, ms"
    )
    release_ms: float = Field(default=120.0, ge=5.0, le=2_000.0, description="Closing time in ms")


class DelayEffect(EffectBase):
    """Echoes with filtered feedback; see ``modulation.delay``."""

    type: Literal["delay"] = "delay"
    time_ms: float = Field(
        default=375.0,
        ge=10.0,
        le=2_000.0,
        description="Time between echoes in ms; a quarter note is 60000 / BPM",
    )
    feedback: float = Field(
        default=0.3, ge=0.0, le=0.9, description="Level of each repeat against the one before"
    )
    wet_level: Mix = Field(default=0.25, description="Echo level, 0 to 1; dry is unchanged")
    low_cut_hz: float = Field(
        default=150.0, ge=20.0, le=2_000.0, description="Remove lows from the echoes below this, Hz"
    )
    high_cut_hz: float = Field(
        default=6_000.0,
        ge=500.0,
        le=20_000.0,
        description="Remove highs from the echoes above this, Hz",
    )
    ping_pong: bool = Field(default=False, description="Alternate the echoes left and right")


class ChorusEffect(EffectBase):
    """A drifting copy that thickens the sound; see ``modulation.chorus``."""

    type: Literal["chorus"] = "chorus"
    rate_hz: float = Field(default=0.8, ge=0.05, le=8.0, description="Speed of the drift, Hz")
    depth_ms: float = Field(default=2.0, ge=0.0, le=10.0, description="Amount of drift in ms")
    delay_ms: float = Field(default=12.0, ge=1.0, le=40.0, description="Delay of the copy in ms")
    mix: Mix = Field(default=0.35, description="0 dry, 1 only the copy")
    width: Mix = Field(default=0.5, description="Difference between left and right, 0 to 1")


Threshold = Annotated[float, Field(ge=-60.0, le=0.0)]
BandRatio = Annotated[float, Field(ge=1.0, le=20.0)]
BandGain = Annotated[float, Field(ge=-12.0, le=12.0)]


class MultibandEffect(EffectBase):
    """Three-band compressor; see ``dynamics.multiband``."""

    type: Literal["multiband"] = "multiband"
    low_crossover_hz: float = Field(
        default=150.0, ge=40.0, le=800.0, description="Border between lows and mids, Hz"
    )
    high_crossover_hz: float = Field(
        default=4_000.0, ge=1_000.0, le=12_000.0, description="Border between mids and highs, Hz"
    )
    low_threshold_db: Threshold = Field(default=-24.0, description="Lows: threshold, dBFS")
    low_ratio: BandRatio = Field(default=2.0, description="Lows: ratio")
    low_gain_db: BandGain = Field(default=0.0, description="Lows: level after compression, dB")
    mid_threshold_db: Threshold = Field(default=-24.0, description="Mids: threshold, dBFS")
    mid_ratio: BandRatio = Field(default=2.0, description="Mids: ratio")
    mid_gain_db: BandGain = Field(default=0.0, description="Mids: level after compression, dB")
    high_threshold_db: Threshold = Field(default=-24.0, description="Highs: threshold, dBFS")
    high_ratio: BandRatio = Field(default=2.0, description="Highs: ratio")
    high_gain_db: BandGain = Field(default=0.0, description="Highs: level after compression, dB")
    attack_ms: float = Field(default=20.0, ge=0.5, le=300.0, description="Attack time in ms")
    release_ms: float = Field(default=150.0, ge=10.0, le=2_000.0, description="Release time in ms")


class SidechainEffect(EffectBase):
    """Ducks a track while another one plays; see ``dynamics.sidechain``.

    The key is the source track after its own chain (without sidechains) and before its
    fader, so soloing, muting, or balancing the source does not change the ducking. It
    works on tracks only, and does nothing when the source is not set or was removed.
    """

    type: Literal["sidechain"] = "sidechain"
    # A track's stored file name. Unlike its id, it survives restoring an older version.
    source: str | None = Field(
        default=None, max_length=255, description="stored_filename of the track that triggers it"
    )
    threshold_db: float = Field(
        default=-30.0, ge=-60.0, le=0.0, description="Peak level of the source to react to, dBFS"
    )
    ratio: float = Field(default=4.0, ge=1.0, le=20.0, description="Strength above the threshold")
    max_reduction_db: float = Field(
        default=9.0, ge=0.0, le=48.0, description="Never turn down by more than this, dB"
    )
    attack_ms: float = Field(default=5.0, ge=0.1, le=200.0, description="Attack time in ms")
    release_ms: float = Field(default=120.0, ge=5.0, le=2_000.0, description="Release time in ms")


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
    | StereoWidthEffect
    | DeEsserEffect
    | GateEffect
    | DelayEffect
    | ChorusEffect
    | MultibandEffect
    | SidechainEffect,
    Field(discriminator="type"),
]
EffectChain = Annotated[list[Effect], Field(max_length=MAX_CHAIN_LENGTH)]

_chain_adapter: TypeAdapter[list[Effect]] = TypeAdapter(EffectChain)


def parse_chain(data: object) -> list[Effect]:
    """Validate a chain loaded from JSON. Raises pydantic.ValidationError if invalid."""
    return _chain_adapter.validate_python(data or [])


def dump_chain(chain: Sequence[Effect]) -> list[dict[str, object]]:
    return [effect.model_dump(mode="json") for effect in chain]


@dataclass(frozen=True)
class SidechainInput:
    """What sidechain effects of one track need to know about the rest of the session."""

    keys: Mapping[str, dynamics.SidechainKey]
    # Where the track starts on the timeline, in frames.
    offset: int


def apply_chain(
    chain: Sequence[Effect],
    audio: AudioBuffer,
    sample_rate: int,
    *,
    sidechain: SidechainInput | None = None,
) -> AudioBuffer:
    """Run every enabled effect in order. Mono input stays mono unless a pan, a
    ping-pong delay, or a wide chorus makes it stereo."""
    for effect in chain:
        if effect.enabled:
            audio = apply_effect(effect, audio, sample_rate, sidechain=sidechain)
    return audio


def _run(plugin: pedalboard.Plugin, audio: AudioBuffer, sample_rate: int) -> AudioBuffer:
    return as_buffer(plugin(audio, sample_rate, reset=True))


def _blend(dry: AudioBuffer, wet: AudioBuffer, mix: float) -> AudioBuffer:
    if mix >= 1.0:
        return wet
    return as_buffer(dry * np.float32(1.0 - mix) + wet * np.float32(mix))


def _settings(effect: EffectBase) -> dict[str, Any]:
    """The settings of an effect whose DSP function takes them under the same names."""
    return effect.model_dump(exclude={"type", "enabled"})


def apply_effect(
    effect: Effect,
    audio: AudioBuffer,
    sample_rate: int,
    *,
    on_gain: Callable[[FloatArray], None] | None = None,
    sidechain: SidechainInput | None = None,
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
        case DeEsserEffect():
            return dynamics.deess(audio, sample_rate, **_settings(effect))
        case GateEffect():
            return dynamics.gate(audio, sample_rate, **_settings(effect))
        case DelayEffect():
            return modulation.delay(audio, sample_rate, **_settings(effect))
        case ChorusEffect():
            return modulation.chorus(audio, sample_rate, **_settings(effect))
        case MultibandEffect():
            return dynamics.multiband(
                audio,
                sample_rate,
                low=dynamics.Band(effect.low_threshold_db, effect.low_ratio, effect.low_gain_db),
                mid=dynamics.Band(effect.mid_threshold_db, effect.mid_ratio, effect.mid_gain_db),
                high=dynamics.Band(
                    effect.high_threshold_db, effect.high_ratio, effect.high_gain_db
                ),
                low_crossover_hz=effect.low_crossover_hz,
                high_crossover_hz=effect.high_crossover_hz,
                attack_ms=effect.attack_ms,
                release_ms=effect.release_ms,
            )
        case SidechainEffect():
            key = sidechain.keys.get(effect.source or "") if sidechain is not None else None
            if sidechain is None or key is None:
                return audio
            settings = _settings(effect)
            del settings["source"]
            return dynamics.sidechain(audio, sample_rate, key, offset=sidechain.offset, **settings)
    raise TypeError(f"Unknown effect {effect!r}")  # pragma: no cover
