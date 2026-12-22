/**
 * Approximate response curves drawn from effect settings (not measured audio): RBJ
 * cookbook biquads for EQ bands, Butterworth magnitude for the high- and low-pass slopes,
 * and the static input/output curve for dynamics.
 */
import type { EQBand } from "../../../api/types";

const SAMPLE_RATE = 48_000;
export const CURVE_MIN_HZ = 20;
export const CURVE_MAX_HZ = 20_000;

/** Log-spaced frequencies across the audible range. */
export function frequencies(points = 96): number[] {
  const lo = Math.log10(CURVE_MIN_HZ);
  const hi = Math.log10(CURVE_MAX_HZ);
  return Array.from({ length: points }, (_, i) => 10 ** (lo + ((hi - lo) * i) / (points - 1)));
}

/** Magnitude in dB of one EQ band at `hz`. */
export function bandDb(band: EQBand, hz: number): number {
  if (!band.enabled || band.gain_db === 0) return 0;
  const f0 = Math.min(band.frequency_hz, SAMPLE_RATE * 0.475);
  const a = 10 ** (band.gain_db / 40);
  const w0 = (2 * Math.PI * f0) / SAMPLE_RATE;
  const cos = Math.cos(w0);
  const alpha = Math.sin(w0) / (2 * band.q);
  let b0: number, b1: number, b2: number, a0: number, a1: number, a2: number;
  if (band.kind === "peak") {
    b0 = 1 + alpha * a;
    b1 = -2 * cos;
    b2 = 1 - alpha * a;
    a0 = 1 + alpha / a;
    a1 = -2 * cos;
    a2 = 1 - alpha / a;
  } else {
    const sq = 2 * Math.sqrt(a) * alpha;
    const sign = band.kind === "low_shelf" ? 1 : -1;
    b0 = a * (a + 1 - sign * (a - 1) * cos + sq);
    b1 = sign * 2 * a * (a - 1 - sign * (a + 1) * cos);
    b2 = a * (a + 1 - sign * (a - 1) * cos - sq);
    a0 = a + 1 + sign * (a - 1) * cos + sq;
    a1 = -sign * 2 * (a - 1 + sign * (a + 1) * cos);
    a2 = a + 1 + sign * (a - 1) * cos - sq;
  }
  const w = (2 * Math.PI * hz) / SAMPLE_RATE;
  const magnitude = (c0: number, c1: number, c2: number) => {
    const re = c0 + c1 * Math.cos(w) + c2 * Math.cos(2 * w);
    const im = -(c1 * Math.sin(w) + c2 * Math.sin(2 * w));
    return Math.hypot(re, im);
  };
  return 20 * Math.log10(magnitude(b0, b1, b2) / magnitude(a0, a1, a2));
}

export function eqDb(bands: EQBand[], hz: number): number {
  return bands.reduce((sum, band) => sum + bandDb(band, hz), 0);
}

/** Butterworth magnitude for a slope of `slope` dB/octave (order = slope / 6). */
export function filterDb(kind: "highpass" | "lowpass", cutoff: number, slope: number, hz: number) {
  const order = slope / 6;
  const ratio = kind === "lowpass" ? hz / cutoff : cutoff / hz;
  return -10 * Math.log10(1 + ratio ** (2 * order));
}

/** Static compressor curve: output level for an input level (dBFS). */
export function compressorOut(input: number, threshold: number, ratio: number, makeup: number) {
  const out = input <= threshold ? input : threshold + (input - threshold) / ratio;
  return out + makeup;
}
