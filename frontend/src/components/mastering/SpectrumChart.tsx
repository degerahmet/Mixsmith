import { AnimatePresence, motion } from "motion/react";

import { formatHz } from "../../audio/format";
import type { Spectrum } from "../../api/types";
import { transition } from "../../design/motion";
import type { MasterSide } from "./compare";
import type { Side } from "./versions";

export interface SpectrumSeries {
  side: Side | MasterSide;
  /** Changes when another version is picked, so the curve fades across. */
  key: string;
  label: string;
  spectrum: Spectrum;
}

const WIDTH = 640;
const HEIGHT = 220;
const PAD = { top: 10, right: 12, bottom: 24, left: 36 };
const MIN_HZ = 20;
const MAX_HZ = 20_000;
const RANGE_DB = 60;
const GRID_HZ = [50, 100, 200, 500, 1000, 2000, 5000, 10_000];
const LABEL_HZ = new Set([100, 1000, 10_000]);

const plotW = WIDTH - PAD.left - PAD.right;
const plotH = HEIGHT - PAD.top - PAD.bottom;

function x(hz: number): number {
  const t = Math.log10(hz / MIN_HZ) / Math.log10(MAX_HZ / MIN_HZ);
  return PAD.left + Math.min(1, Math.max(0, t)) * plotW;
}

function makeY(top: number) {
  return (db: number) => PAD.top + (Math.min(RANGE_DB, Math.max(0, top - db)) / RANGE_DB) * plotH;
}

function bandsInRange(spectrum: Spectrum) {
  return spectrum.bands.filter(
    (band) =>
      band.center_hz >= MIN_HZ && band.center_hz <= MAX_HZ && Number.isFinite(band.level_db),
  );
}

/**
 * Measured spectrum (fractional-octave band levels from the render analysis) on a log
 * frequency axis. Levels are relative: the loudest band of the shown versions sits near
 * the top, so A and B are drawn on the same scale.
 */
export function SpectrumChart({ series }: { series: SpectrumSeries[] }) {
  const all = series.flatMap((s) => bandsInRange(s.spectrum).map((band) => band.level_db));
  if (all.length === 0) {
    return <p className="muted small">The analysis has no spectrum bands to draw.</p>;
  }
  const top = Math.ceil(Math.max(...all) / 6) * 6;
  const y = makeY(top);
  const gridDb = [0, 12, 24, 36, 48, 60].map((step) => top - step);

  const description = series
    .map(
      (s) =>
        `${s.side}, ${s.label}: centroid ${formatHz(s.spectrum.centroid_hz)}, tilt ${s.spectrum.tilt_db_per_octave.toFixed(1)} dB per octave`,
    )
    .join(". ");

  return (
    <svg
      className="ms-spectrum"
      viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
      role="img"
      aria-label={`Spectrum. ${description}`}
    >
      <g className="ms-spectrum-grid" aria-hidden="true">
        {gridDb.map((db) => (
          <g key={db}>
            <line x1={PAD.left} x2={WIDTH - PAD.right} y1={y(db)} y2={y(db)} />
            <text x={PAD.left - 6} y={y(db) + 3} textAnchor="end">
              {db}
            </text>
          </g>
        ))}
        {GRID_HZ.map((hz) => (
          <g key={hz}>
            <line x1={x(hz)} x2={x(hz)} y1={PAD.top} y2={HEIGHT - PAD.bottom} />
            {LABEL_HZ.has(hz) && (
              <text x={x(hz)} y={HEIGHT - 6} textAnchor="middle">
                {formatHz(hz)}
              </text>
            )}
          </g>
        ))}
      </g>
      <AnimatePresence initial={false}>
        {series.map((s) => {
          const bands = bandsInRange(s.spectrum);
          if (bands.length === 0) return null;
          const points = bands.map((band) => `${x(band.center_hz)},${y(band.level_db)}`);
          const line = `M${points.join("L")}`;
          const area = `${line}L${x(bands.at(-1)!.center_hz)},${HEIGHT - PAD.bottom}L${x(bands[0]!.center_hz)},${HEIGHT - PAD.bottom}Z`;
          return (
            <motion.g
              key={`${s.side}-${s.key}`}
              className="ms-spectrum-series"
              data-side={s.side}
              data-tone={s.side}
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              transition={transition.layout}
            >
              <path className="ms-spectrum-area" d={area} />
              <path className="ms-spectrum-line" d={line} />
            </motion.g>
          );
        })}
      </AnimatePresence>
    </svg>
  );
}
