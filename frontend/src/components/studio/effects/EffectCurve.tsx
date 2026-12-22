import type { Effect } from "../../../api/types";
import { CURVE_MAX_HZ, CURVE_MIN_HZ, compressorOut, eqDb, filterDb, frequencies } from "./curves";

const W = 200;
const H = 64;

function toPath(points: [number, number][]): string {
  return points
    .map(([x, y], i) => `${i === 0 ? "M" : "L"}${x.toFixed(1)} ${y.toFixed(1)}`)
    .join(" ");
}

const xOfHz = (hz: number) =>
  (Math.log10(hz / CURVE_MIN_HZ) / Math.log10(CURVE_MAX_HZ / CURVE_MIN_HZ)) * W;

function FrequencyCurve({
  response,
  top,
  bottom,
  label,
}: {
  response: (hz: number) => number;
  /** dB at the top and bottom edges. */
  top: number;
  bottom: number;
  label: string;
}) {
  const yOf = (db: number) =>
    3 + ((top - Math.max(bottom, Math.min(top, db))) / (top - bottom)) * (H - 6);
  const zero = yOf(0);
  const points = frequencies().map((hz) => [xOfHz(hz), yOf(response(hz))] as [number, number]);
  const line = toPath(points);
  return (
    <svg
      className="fx-curve"
      viewBox={`0 0 ${W} ${H}`}
      preserveAspectRatio="none"
      role="img"
      aria-label={label}
    >
      {[100, 1000, 10_000].map((hz) => (
        <line key={hz} className="fx-curve-grid" x1={xOfHz(hz)} x2={xOfHz(hz)} y1={0} y2={H} />
      ))}
      <line className="fx-curve-zero" x1={0} x2={W} y1={zero} y2={zero} />
      <path className="fx-curve-fill" d={`${line} L${W} ${zero} L0 ${zero} Z`} />
      <path className="fx-curve-line" d={line} />
    </svg>
  );
}

function LevelCurve({ out, label }: { out: (input: number) => number; label: string }) {
  // Input and output both span -60 to 0 dBFS.
  const map = (db: number) => (Math.max(-60, Math.min(0, db)) + 60) / 60;
  const points: [number, number][] = [];
  for (let input = -60; input <= 0; input += 1) {
    points.push([map(input) * W, H - map(out(input)) * H]);
  }
  return (
    <svg
      className="fx-curve"
      viewBox={`0 0 ${W} ${H}`}
      preserveAspectRatio="none"
      role="img"
      aria-label={label}
    >
      <line className="fx-curve-zero" x1={0} y1={H} x2={W} y2={0} />
      <path className="fx-curve-line" d={toPath(points)} />
    </svg>
  );
}

/** A small curve drawn from the settings, for the effects where one is meaningful. */
export function EffectCurve({ effect }: { effect: Effect }) {
  switch (effect.type) {
    case "eq":
      return (
        <FrequencyCurve
          top={18}
          bottom={-18}
          response={(hz) => eqDb(effect.bands, hz)}
          label="Approximate EQ curve of these settings"
        />
      );
    case "highpass":
    case "lowpass":
      return (
        <FrequencyCurve
          top={6}
          bottom={-36}
          response={(hz) =>
            filterDb(effect.type, effect.frequency_hz, effect.slope_db_per_octave, hz)
          }
          label={`Approximate ${effect.type === "highpass" ? "high-pass" : "low-pass"} curve of these settings`}
        />
      );
    case "compressor":
      return (
        <LevelCurve
          out={(input) =>
            compressorOut(input, effect.threshold_db, effect.ratio, effect.makeup_gain_db)
          }
          label="Static compression curve: output level against input level"
        />
      );
    case "limiter":
      return (
        <LevelCurve
          out={(input) => Math.min(input + effect.input_gain_db, effect.ceiling_db)}
          label="Limiter curve: output never rises above the ceiling"
        />
      );
    default:
      return null;
  }
}
