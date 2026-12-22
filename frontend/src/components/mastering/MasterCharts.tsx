import { useState } from "react";

import type {
  Mastering,
  MasteringCandidate,
  PremasterReport,
  ReferenceComparison,
} from "../../api/masteringTypes";
import { formatDb, formatHz } from "../../audio/format";
import { EmptyState } from "../Status";
import { SegmentedControl } from "../ui/Tabs";
import { SIDE_LABELS, type SideInfo } from "./compare";
import { SpectrumChart } from "./SpectrumChart";
import { TimeChart, type TimeSeries } from "./TimeChart";

type View = "numbers" | "spectrum" | "time" | "reduction" | "balance";

const BAND_LABELS: Record<string, string> = {
  sub_bass: "Sub bass",
  bass: "Bass",
  low_mid: "Low mids",
  mid: "Mids",
  high_mid: "High mids",
  presence: "Presence",
  air: "Air",
};

const fmt = (value: number | null | undefined, unit: string, digits = 1) =>
  value === null || value === undefined ? "n/a" : `${value.toFixed(digits)} ${unit}`.trim();

const ROWS: { label: string; unit: string; digits?: number; read: Reader }[] = [
  { label: "Integrated loudness", unit: "LUFS", read: (r) => r.base.loudness.integrated_lufs },
  { label: "Loudness range", unit: "LU", read: (r) => r.base.loudness.loudness_range_lu },
  { label: "Max short-term", unit: "LUFS", read: (r) => r.base.loudness.max_short_term_lufs },
  { label: "True peak", unit: "dBTP", read: (r) => r.base.levels.true_peak_dbtp },
  { label: "Sample peak", unit: "dBFS", read: (r) => r.base.levels.sample_peak_dbfs },
  { label: "Clipped samples", unit: "", digits: 0, read: (r) => r.base.clipping.clipped_samples },
  { label: "Crest factor", unit: "dB", read: (r) => r.base.levels.crest_factor_db },
  { label: "Peak to loudness (PLR)", unit: "dB", read: (r) => r.base.levels.plr_db },
  { label: "Attacks per second", unit: "", read: (r) => r.transient_density },
  { label: "Stereo correlation", unit: "", digits: 2, read: (r) => r.base.stereo.correlation },
  { label: "Side to mid", unit: "dB", read: (r) => r.base.stereo.side_to_mid_db },
  { label: "Change in mono", unit: "dB", read: (r) => r.mono_sum_change_db },
];
type Reader = (report: PremasterReport) => number | null;

interface MasterChartsProps {
  item: Mastering;
  candidate: MasteringCandidate | null;
  sides: SideInfo[];
  duration: number;
  comparison: ReferenceComparison | null;
}

/** Every measurement of the compared files. All values come from rendered audio. */
export function MasterCharts({ item, candidate, sides, duration, comparison }: MasterChartsProps) {
  const [view, setView] = useState<View>("numbers");
  const measured = sides.flatMap((s) => (s.report ? [{ ...s, report: s.report }] : []));
  if (measured.length === 0) {
    return <EmptyState title="Nothing measured yet" icon="gauge" />;
  }

  const over = (read: (report: PremasterReport) => [number, number | null][]): TimeSeries[] =>
    measured.map(({ side, report, playback }) => ({
      key: side,
      label: SIDE_LABELS[side],
      tone: side,
      points: read(report).map(([time, value]) => [time + (playback.offset ?? 0), value]),
    }));

  return (
    <div className="mw-measure">
      <SegmentedControl
        size="sm"
        label="Measurement view"
        value={view}
        onValueChange={setView}
        items={[
          { value: "numbers", label: "Numbers" },
          { value: "spectrum", label: "Spectrum" },
          { value: "time", label: "Over time" },
          { value: "reduction", label: "Gain reduction" },
          { value: "balance", label: "Balance" },
        ]}
      />
      {candidate?.duration_seconds != null && (
        <p className="panel-hint">
          This master is a preview of {candidate.duration_seconds.toFixed(0)} seconds. Its numbers
          cover only that part; the original's cover the whole track.
        </p>
      )}

      {view === "numbers" && (
        <table className="ms-table">
          <thead>
            <tr>
              <th scope="col">
                <span className="visually-hidden">Measurement</span>
              </th>
              {measured.map(({ side }) => (
                <th key={side} scope="col">
                  <span className="mw-th" data-tone={side}>
                    <span className="mw-dot" aria-hidden="true" />
                    {SIDE_LABELS[side]}
                  </span>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {ROWS.map((row) => (
              <tr key={row.label}>
                <th scope="row">{row.label}</th>
                {measured.map(({ side, report }) => (
                  <td key={side} className="tech">
                    {fmt(row.read(report), row.unit, row.digits)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {view === "spectrum" && (
        <>
          <Legend sides={measured} />
          <SpectrumChart
            series={measured.map(({ side, report, playback }) => ({
              side,
              key: playback.key,
              label: SIDE_LABELS[side],
              spectrum: report.base.spectrum,
            }))}
          />
        </>
      )}

      {view === "time" && (
        <>
          <TimeChart
            title="Short-term loudness"
            unit="LUFS"
            series={over((r) => r.timeline.map((p) => [p.time_seconds, p.short_term_lufs]))}
            duration={duration}
            min={-40}
            max={0}
            ticks={[0, -10, -20, -30, -40]}
            limit={
              item.config?.targets.integrated_lufs != null
                ? { value: item.config.targets.integrated_lufs, label: "Target (integrated)" }
                : undefined
            }
          />
          <TimeChart
            title="True peak"
            unit="dBTP"
            series={over((r) => r.slices.map((s) => [s.start_seconds, s.true_peak_dbtp]))}
            duration={duration}
            min={-30}
            max={3}
            ticks={[0, -10, -20, -30]}
            limit={
              item.config
                ? { value: item.config.targets.true_peak_dbtp, label: "Ceiling" }
                : undefined
            }
          />
          <TimeChart
            title="Stereo correlation"
            unit=""
            digits={2}
            series={over((r) => r.slices.map((s) => [s.start_seconds, s.correlation]))}
            duration={duration}
            min={-1}
            max={1}
            ticks={[1, 0, -1]}
          />
        </>
      )}

      {view === "reduction" && <Reduction candidate={candidate} duration={duration} />}

      {view === "balance" && <Balance sides={measured} comparison={comparison} />}
    </div>
  );
}

function Legend({ sides }: { sides: { side: SideInfo["side"] }[] }) {
  return (
    <div className="mw-legend">
      {sides.map(({ side }) => (
        <span key={side} className="mw-legend-item">
          <svg width="18" height="8" aria-hidden="true" data-tone={side}>
            <line className="mw-line" x1="0" x2="18" y1="4" y2="4" />
          </svg>
          {SIDE_LABELS[side]}
        </span>
      ))}
    </div>
  );
}

function Reduction({
  candidate,
  duration,
}: {
  candidate: MasteringCandidate | null;
  duration: number;
}) {
  if (!candidate || candidate.gain_reduction.length === 0) {
    return (
      <EmptyState title="No gain reduction to show" icon="activity">
        <p className="muted small">
          {candidate
            ? "This master has no active compressor or limiter."
            : "Render a master to see how hard its compressor and limiter work."}
        </p>
      </EmptyState>
    );
  }
  const start = candidate.start_seconds ?? 0;
  const length = candidate.analysis?.base.duration_seconds ?? duration;
  return (
    <>
      {candidate.gain_reduction.map((reduction) => (
        <div key={reduction.stage_id}>
          <TimeChart
            title={reduction.type === "limiter" ? "Limiter" : "Compressor"}
            unit="dB"
            series={[
              {
                key: reduction.stage_id,
                label: "Reduction",
                tone: "reduction",
                points: reduction.history_db.map((value, index, all) => [
                  start + (index / all.length) * length,
                  -value,
                ]),
              },
            ]}
            duration={duration}
            min={-12}
            max={0}
            ticks={[0, -3, -6, -9, -12]}
          />
          <p className="panel-hint">
            At most {fmt(reduction.max_db, "dB")}, {fmt(reduction.mean_active_db, "dB")} on average
            while working, active {Math.round(reduction.active_ratio * 100)}% of the time.
          </p>
        </div>
      ))}
    </>
  );
}

function Balance({
  sides,
  comparison,
}: {
  sides: { side: SideInfo["side"]; report: PremasterReport }[];
  comparison: ReferenceComparison | null;
}) {
  const source = sides.find((s) => s.side === "source")?.report;
  const master = sides.find((s) => s.side === "master")?.report;
  return (
    <>
      <table className="ms-table">
        <caption className="mw-caption">
          Each band against the whole file, so overall loudness does not matter.
        </caption>
        <thead>
          <tr>
            <th scope="col">Band</th>
            {sides.map(({ side }) => (
              <th key={side} scope="col">
                <span className="mw-th" data-tone={side}>
                  <span className="mw-dot" aria-hidden="true" />
                  {SIDE_LABELS[side]}
                </span>
              </th>
            ))}
            {source && master && <th scope="col">Change</th>}
          </tr>
        </thead>
        <tbody>
          {Object.entries(BAND_LABELS).map(([band, label]) => {
            const before = source?.bands[band];
            const after = master?.bands[band];
            const change = before && after ? after.relative_db - before.relative_db : null;
            const any = before ?? after ?? sides[0]?.report.bands[band];
            return (
              <tr key={band}>
                <th scope="row">
                  {label}
                  {any && (
                    <span className="mw-band-range tech">
                      {formatHz(any.low_hz)} to {formatHz(any.high_hz)}
                    </span>
                  )}
                </th>
                {sides.map(({ side, report }) => (
                  <td key={side} className="tech">
                    {fmt(report.bands[band]?.relative_db, "dB")}
                  </td>
                ))}
                {source && master && (
                  <td className="tech mw-change">
                    <span className="mw-bar" aria-hidden="true">
                      <span
                        data-sign={(change ?? 0) < 0 ? "down" : "up"}
                        style={{ width: `${Math.min(50, Math.abs(change ?? 0) * (50 / 6))}%` }}
                      />
                    </span>
                    {change === null ? "n/a" : formatDb(change)}
                  </td>
                )}
              </tr>
            );
          })}
        </tbody>
      </table>
      {comparison && comparison.recommendations.length > 0 && (
        <section className="mw-section">
          <h3 className="section-label">Original against the reference</h3>
          <ul className="mw-notes">
            {comparison.recommendations.map((note) => (
              <li key={note}>{note}</li>
            ))}
          </ul>
        </section>
      )}
    </>
  );
}
