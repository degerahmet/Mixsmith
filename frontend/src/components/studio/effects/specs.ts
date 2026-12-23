/**
 * Effect parameters, defaults, and ranges. Mirrors the Pydantic models in
 * backend/app/audio/effects.py (Field defaults and ge/le limits); keep the two in step.
 */
import { formatDb, formatHz, formatPan } from "../../../audio/format";
import type { EQBand, Effect } from "../../../api/types";
import type { IconName } from "../../ui/Icon";

export type EffectType = Effect["type"];
type EffectOf<T extends EffectType> = Effect & { type: T };

export const SLOPES = [6, 12, 18, 24, 36, 48] as const;
export const MAX_EQ_BANDS = 12;
export const MAX_CHAIN_LENGTH = 32;
export const FREQ_MIN = 10;
export const FREQ_MAX = 24_000;

export const formatMs = (ms: number) =>
  ms >= 1000 ? `${(ms / 1000).toFixed(2)} s` : `${ms < 10 ? ms.toFixed(1) : Math.round(ms)} ms`;
export const formatRatio = (ratio: number) => `${ratio.toFixed(ratio < 10 ? 1 : 0)}:1`;
export const formatPercent = (value: number) => `${Math.round(value * 100)}%`;
const formatRate = (hz: number) => `${hz.toFixed(2)} Hz`;
const formatGain = (db: number) => formatDb(db, "dB");

export interface ParamSpec {
  key: string;
  label: string;
  min: number;
  max: number;
  step: number;
  format: (value: number) => string;
  log?: boolean;
  /** Arc origin on the knob (0 for gains and pan). */
  origin?: number;
  /** Hidden under "More settings" until expanded. */
  advanced?: boolean;
}

const freq = (label: string): ParamSpec => ({
  key: "frequency_hz",
  label,
  min: FREQ_MIN,
  max: FREQ_MAX,
  step: 1,
  format: formatHz,
  log: true,
});

export const PARAMS: Record<EffectType, ParamSpec[]> = {
  gain: [
    { key: "gain_db", label: "Gain", min: -96, max: 24, step: 0.1, format: formatGain, origin: 0 },
  ],
  pan: [{ key: "pan", label: "Pan", min: -1, max: 1, step: 0.01, format: formatPan, origin: 0 }],
  highpass: [freq("Cutoff")],
  lowpass: [freq("Cutoff")],
  eq: [],
  compressor: [
    { key: "threshold_db", label: "Threshold", min: -60, max: 0, step: 0.5, format: formatGain },
    { key: "ratio", label: "Ratio", min: 1, max: 30, step: 0.1, format: formatRatio, log: true },
    {
      key: "makeup_gain_db",
      label: "Makeup",
      min: -24,
      max: 24,
      step: 0.1,
      format: formatGain,
      origin: 0,
    },
    {
      key: "attack_ms",
      label: "Attack",
      min: 0.1,
      max: 500,
      step: 0.1,
      format: formatMs,
      log: true,
      advanced: true,
    },
    {
      key: "release_ms",
      label: "Release",
      min: 1,
      max: 5000,
      step: 1,
      format: formatMs,
      log: true,
      advanced: true,
    },
    {
      key: "mix",
      label: "Mix",
      min: 0,
      max: 1,
      step: 0.01,
      format: formatPercent,
      advanced: true,
    },
  ],
  limiter: [
    { key: "ceiling_db", label: "Ceiling", min: -24, max: 0, step: 0.1, format: formatGain },
    {
      key: "input_gain_db",
      label: "Drive",
      min: -24,
      max: 24,
      step: 0.1,
      format: formatGain,
      origin: 0,
    },
    {
      key: "release_ms",
      label: "Release",
      min: 1,
      max: 2000,
      step: 1,
      format: formatMs,
      log: true,
      advanced: true,
    },
    {
      key: "lookahead_ms",
      label: "Look-ahead",
      min: 0.5,
      max: 20,
      step: 0.1,
      format: formatMs,
      advanced: true,
    },
  ],
  reverb: [
    { key: "room_size", label: "Room size", min: 0, max: 1, step: 0.01, format: formatPercent },
    { key: "wet_level", label: "Wet", min: 0, max: 1, step: 0.01, format: formatPercent },
    {
      key: "damping",
      label: "Damping",
      min: 0,
      max: 1,
      step: 0.01,
      format: formatPercent,
      advanced: true,
    },
    {
      key: "dry_level",
      label: "Dry",
      min: 0,
      max: 1,
      step: 0.01,
      format: formatPercent,
      advanced: true,
    },
    {
      key: "width",
      label: "Width",
      min: 0,
      max: 1,
      step: 0.01,
      format: formatPercent,
      advanced: true,
    },
  ],
  saturation: [
    { key: "drive_db", label: "Drive", min: 0, max: 48, step: 0.1, format: formatGain },
    { key: "mix", label: "Mix", min: 0, max: 1, step: 0.01, format: formatPercent },
    {
      key: "output_gain_db",
      label: "Output",
      min: -24,
      max: 24,
      step: 0.1,
      format: formatGain,
      origin: 0,
      advanced: true,
    },
  ],
  stereo_width: [
    {
      key: "width",
      label: "Width",
      min: 0,
      max: 2,
      step: 0.01,
      format: formatPercent,
      origin: 1,
    },
  ],
  deesser: [
    {
      key: "frequency_hz",
      label: "From",
      min: 2000,
      max: 12000,
      step: 1,
      format: formatHz,
      log: true,
    },
    { key: "threshold_db", label: "Threshold", min: -80, max: 0, step: 0.5, format: formatGain },
    { key: "max_reduction_db", label: "Max cut", min: 0, max: 24, step: 0.1, format: formatGain },
    {
      key: "ratio",
      label: "Ratio",
      min: 1,
      max: 20,
      step: 0.1,
      format: formatRatio,
      log: true,
      advanced: true,
    },
    {
      key: "attack_ms",
      label: "Attack",
      min: 0.1,
      max: 50,
      step: 0.1,
      format: formatMs,
      log: true,
      advanced: true,
    },
    {
      key: "release_ms",
      label: "Release",
      min: 5,
      max: 500,
      step: 1,
      format: formatMs,
      log: true,
      advanced: true,
    },
  ],
  gate: [
    { key: "threshold_db", label: "Threshold", min: -90, max: 0, step: 0.5, format: formatGain },
    { key: "reduction_db", label: "Reduction", min: 0, max: 90, step: 0.5, format: formatGain },
    { key: "hold_ms", label: "Hold", min: 0, max: 1000, step: 1, format: formatMs },
    {
      key: "hysteresis_db",
      label: "Hysteresis",
      min: 0,
      max: 24,
      step: 0.5,
      format: formatGain,
      advanced: true,
    },
    {
      key: "attack_ms",
      label: "Attack",
      min: 0.1,
      max: 100,
      step: 0.1,
      format: formatMs,
      log: true,
      advanced: true,
    },
    {
      key: "release_ms",
      label: "Release",
      min: 5,
      max: 2000,
      step: 1,
      format: formatMs,
      log: true,
      advanced: true,
    },
  ],
  delay: [
    { key: "time_ms", label: "Time", min: 10, max: 2000, step: 1, format: formatMs, log: true },
    { key: "feedback", label: "Feedback", min: 0, max: 0.9, step: 0.01, format: formatPercent },
    { key: "wet_level", label: "Wet", min: 0, max: 1, step: 0.01, format: formatPercent },
    {
      key: "low_cut_hz",
      label: "Low cut",
      min: 20,
      max: 2000,
      step: 1,
      format: formatHz,
      log: true,
      advanced: true,
    },
    {
      key: "high_cut_hz",
      label: "High cut",
      min: 500,
      max: 20000,
      step: 1,
      format: formatHz,
      log: true,
      advanced: true,
    },
  ],
  multiband: [
    {
      key: "low_threshold_db",
      label: "Low thresh.",
      min: -60,
      max: 0,
      step: 0.5,
      format: formatGain,
    },
    {
      key: "low_ratio",
      label: "Low ratio",
      min: 1,
      max: 20,
      step: 0.1,
      format: formatRatio,
      log: true,
    },
    {
      key: "low_gain_db",
      label: "Low level",
      min: -12,
      max: 12,
      step: 0.1,
      format: formatGain,
      origin: 0,
    },
    {
      key: "mid_threshold_db",
      label: "Mid thresh.",
      min: -60,
      max: 0,
      step: 0.5,
      format: formatGain,
    },
    {
      key: "mid_ratio",
      label: "Mid ratio",
      min: 1,
      max: 20,
      step: 0.1,
      format: formatRatio,
      log: true,
    },
    {
      key: "mid_gain_db",
      label: "Mid level",
      min: -12,
      max: 12,
      step: 0.1,
      format: formatGain,
      origin: 0,
    },
    {
      key: "high_threshold_db",
      label: "High thresh.",
      min: -60,
      max: 0,
      step: 0.5,
      format: formatGain,
    },
    {
      key: "high_ratio",
      label: "High ratio",
      min: 1,
      max: 20,
      step: 0.1,
      format: formatRatio,
      log: true,
    },
    {
      key: "high_gain_db",
      label: "High level",
      min: -12,
      max: 12,
      step: 0.1,
      format: formatGain,
      origin: 0,
    },
    {
      key: "low_crossover_hz",
      label: "Low to mid",
      min: 40,
      max: 800,
      step: 1,
      format: formatHz,
      log: true,
      advanced: true,
    },
    {
      key: "high_crossover_hz",
      label: "Mid to high",
      min: 1000,
      max: 12000,
      step: 1,
      format: formatHz,
      log: true,
      advanced: true,
    },
    {
      key: "attack_ms",
      label: "Attack",
      min: 0.5,
      max: 300,
      step: 0.1,
      format: formatMs,
      log: true,
      advanced: true,
    },
    {
      key: "release_ms",
      label: "Release",
      min: 10,
      max: 2000,
      step: 1,
      format: formatMs,
      log: true,
      advanced: true,
    },
  ],
  sidechain: [
    { key: "threshold_db", label: "Threshold", min: -60, max: 0, step: 0.5, format: formatGain },
    { key: "max_reduction_db", label: "Max cut", min: 0, max: 48, step: 0.1, format: formatGain },
    {
      key: "release_ms",
      label: "Release",
      min: 5,
      max: 2000,
      step: 1,
      format: formatMs,
      log: true,
    },
    {
      key: "ratio",
      label: "Ratio",
      min: 1,
      max: 20,
      step: 0.1,
      format: formatRatio,
      log: true,
      advanced: true,
    },
    {
      key: "attack_ms",
      label: "Attack",
      min: 0.1,
      max: 200,
      step: 0.1,
      format: formatMs,
      log: true,
      advanced: true,
    },
  ],
  chorus: [
    { key: "rate_hz", label: "Rate", min: 0.05, max: 8, step: 0.01, format: formatRate, log: true },
    { key: "depth_ms", label: "Depth", min: 0, max: 10, step: 0.1, format: formatMs },
    { key: "mix", label: "Mix", min: 0, max: 1, step: 0.01, format: formatPercent },
    {
      key: "delay_ms",
      label: "Delay",
      min: 1,
      max: 40,
      step: 0.1,
      format: formatMs,
      advanced: true,
    },
    {
      key: "width",
      label: "Width",
      min: 0,
      max: 1,
      step: 0.01,
      format: formatPercent,
      advanced: true,
    },
  ],
};

/** Shown for stereo width while the low end is centered (mono_below_hz is not null). */
export const MONO_BELOW_PARAM: ParamSpec = {
  key: "mono_below_hz",
  label: "Center below",
  min: 20,
  max: 500,
  step: 1,
  format: formatHz,
  log: true,
};
export const DEFAULT_MONO_BELOW_HZ = 120;

export const BAND_PARAMS: ParamSpec[] = [
  freq("Frequency"),
  { key: "gain_db", label: "Gain", min: -24, max: 24, step: 0.1, format: formatGain, origin: 0 },
  { key: "q", label: "Q", min: 0.1, max: 18, step: 0.01, format: (q) => q.toFixed(2), log: true },
];

export const DEFAULT_BAND: EQBand = {
  kind: "peak",
  frequency_hz: 1000,
  gain_db: 0,
  q: 0.7071,
  enabled: true,
};

export const DEFAULTS: { [T in EffectType]: EffectOf<T> } = {
  gain: { type: "gain", enabled: true, gain_db: 0 },
  pan: { type: "pan", enabled: true, pan: 0 },
  highpass: { type: "highpass", enabled: true, frequency_hz: 80, slope_db_per_octave: 12 },
  lowpass: { type: "lowpass", enabled: true, frequency_hz: 18_000, slope_db_per_octave: 12 },
  eq: { type: "eq", enabled: true, bands: [] },
  compressor: {
    type: "compressor",
    enabled: true,
    threshold_db: -18,
    ratio: 3,
    attack_ms: 10,
    release_ms: 100,
    makeup_gain_db: 0,
    mix: 1,
    link_channels: false,
  },
  limiter: {
    type: "limiter",
    enabled: true,
    ceiling_db: -1,
    input_gain_db: 0,
    release_ms: 100,
    lookahead_ms: 5,
    true_peak: true,
  },
  reverb: {
    type: "reverb",
    enabled: true,
    room_size: 0.5,
    damping: 0.5,
    wet_level: 0.25,
    dry_level: 0.8,
    width: 1,
  },
  saturation: {
    type: "saturation",
    enabled: true,
    drive_db: 6,
    mix: 1,
    output_gain_db: 0,
    oversampling: 1,
  },
  stereo_width: { type: "stereo_width", enabled: true, width: 1, mono_below_hz: null },
  deesser: {
    type: "deesser",
    enabled: true,
    frequency_hz: 5500,
    threshold_db: -30,
    ratio: 4,
    max_reduction_db: 8,
    attack_ms: 1,
    release_ms: 60,
  },
  gate: {
    type: "gate",
    enabled: true,
    threshold_db: -45,
    hysteresis_db: 6,
    reduction_db: 24,
    attack_ms: 2,
    hold_ms: 60,
    release_ms: 120,
  },
  delay: {
    type: "delay",
    enabled: true,
    time_ms: 375,
    feedback: 0.3,
    wet_level: 0.25,
    low_cut_hz: 150,
    high_cut_hz: 6000,
    ping_pong: false,
  },
  multiband: {
    type: "multiband",
    enabled: true,
    low_crossover_hz: 150,
    high_crossover_hz: 4000,
    low_threshold_db: -24,
    low_ratio: 2,
    low_gain_db: 0,
    mid_threshold_db: -24,
    mid_ratio: 2,
    mid_gain_db: 0,
    high_threshold_db: -24,
    high_ratio: 2,
    high_gain_db: 0,
    attack_ms: 20,
    release_ms: 150,
  },
  sidechain: {
    type: "sidechain",
    enabled: true,
    source: null,
    threshold_db: -30,
    ratio: 4,
    max_reduction_db: 9,
    attack_ms: 5,
    release_ms: 120,
  },
  chorus: {
    type: "chorus",
    enabled: true,
    rate_hz: 0.8,
    depth_ms: 2,
    delay_ms: 12,
    mix: 0.35,
    width: 0.5,
  },
};

export interface EffectMeta {
  name: string;
  icon: IconName;
  description: string;
}

export const META: Record<EffectType, EffectMeta> = {
  eq: { name: "Equalizer", icon: "sliders", description: "Shape tone with bells and shelves" },
  highpass: { name: "High-pass", icon: "waves", description: "Remove rumble below a frequency" },
  lowpass: { name: "Low-pass", icon: "waves", description: "Soften highs above a frequency" },
  compressor: { name: "Compressor", icon: "gauge", description: "Even out dynamics" },
  limiter: { name: "Limiter", icon: "activity", description: "Catch peaks under a ceiling" },
  saturation: { name: "Saturation", icon: "sparkles", description: "Add warmth and grit" },
  reverb: { name: "Reverb", icon: "headphones", description: "Place it in a room" },
  stereo_width: {
    name: "Stereo width",
    icon: "maximize",
    description: "Narrow or widen the sides",
  },
  deesser: { name: "De-esser", icon: "mic", description: "Soften loud s sounds" },
  gate: { name: "Gate", icon: "activity", description: "Quiet the gaps between sounds" },
  delay: { name: "Delay", icon: "repeat", description: "Add echoes" },
  chorus: { name: "Chorus", icon: "layers", description: "Thicken and spread the sound" },
  multiband: {
    name: "Multiband",
    icon: "gauge",
    description: "Compress lows, mids, and highs apart",
  },
  sidechain: { name: "Sidechain", icon: "waves", description: "Duck while another track plays" },
  gain: { name: "Gain", icon: "volume", description: "Turn the level up or down" },
  pan: { name: "Pan", icon: "audio-lines", description: "Place it left or right" },
};

/** Menu order for "Add effect". */
export const EFFECT_ORDER: EffectType[] = [
  "eq",
  "highpass",
  "lowpass",
  "compressor",
  "multiband",
  "sidechain",
  "deesser",
  "gate",
  "saturation",
  "reverb",
  "delay",
  "chorus",
  "stereo_width",
  "limiter",
  "gain",
  "pan",
];

/** Effects that need another track, so they are not for the master bus or a master. */
export const TRACK_ONLY: readonly EffectType[] = ["sidechain"];

export function readNumber(effect: Effect | EQBand, key: string): number {
  const value = (effect as unknown as Record<string, unknown>)[key];
  return typeof value === "number" ? value : 0;
}
