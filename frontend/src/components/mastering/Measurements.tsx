import type { ReactNode } from "react";

import { formatDb, formatHz } from "../../audio/format";
import type { AnalysisReport, ProjectSettings } from "../../api/types";
import { EmptyState } from "../Status";
import { Button } from "../ui/Button";
import { Icon } from "../ui/Icon";
import { SpectrumChart, type SpectrumSeries } from "./SpectrumChart";
import { type Side, type VersionOption, versionLabel } from "./versions";

export interface MeasuredVersion {
  side: Side;
  option: VersionOption | undefined;
  analysis: AnalysisReport | null;
}

interface MeasurementsProps {
  versions: MeasuredVersion[];
  settings: ProjectSettings;
  onRenderPreview: () => void;
  rendering: boolean;
}

function fmt(value: number | null | undefined, unit: string, digits = 1): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "n/a";
  return `${value.toFixed(digits)} ${unit}`.trim();
}

/** Horizontal scale with a target tick and one marker per measured version. */
function Scale({
  label,
  min,
  max,
  target,
  targetLabel,
  overTarget = false,
  markers,
}: {
  label: string;
  min: number;
  max: number;
  target: number;
  targetLabel: string;
  /** Shade the zone above the target (true peak ceiling). */
  overTarget?: boolean;
  markers: { side: Side; value: number }[];
}) {
  const pct = (value: number) => ((Math.min(max, Math.max(min, value)) - min) / (max - min)) * 100;
  return (
    <div className="ms-scale" aria-hidden="true" title={label}>
      <div className="ms-scale-track">
        {overTarget && (
          <span className="ms-scale-over" style={{ left: `${pct(target)}%`, right: 0 }} />
        )}
        <span className="ms-scale-target" style={{ left: `${pct(target)}%` }}>
          <span className="ms-scale-target-label tech">{targetLabel}</span>
        </span>
        {markers.map((marker) => (
          <span
            key={marker.side}
            className="ms-scale-marker"
            data-side={marker.side}
            style={{ left: `${pct(marker.value)}%` }}
          >
            {marker.side}
          </span>
        ))}
      </div>
      <div className="ms-scale-ends tech">
        <span>{min}</span>
        <span>{max}</span>
      </div>
    </div>
  );
}

function Readout({ side, value, note }: { side: Side; value: string; note: ReactNode }) {
  return (
    <div className="ms-readout" data-side={side}>
      <span className="ms-side-badge" data-side={side}>
        {side}
      </span>
      <span className="ms-readout-value tech">{value}</span>
      <span className="ms-readout-note">{note}</span>
    </div>
  );
}

interface Row {
  label: string;
  value: (a: AnalysisReport) => string;
}

const GROUPS: { title: string; rows: Row[] }[] = [
  {
    title: "Loudness",
    rows: [
      { label: "Integrated", value: (a) => fmt(a.loudness.integrated_lufs, "LUFS") },
      { label: "Loudness range", value: (a) => fmt(a.loudness.loudness_range_lu, "LU") },
      { label: "Max short-term", value: (a) => fmt(a.loudness.max_short_term_lufs, "LUFS") },
      { label: "Max momentary", value: (a) => fmt(a.loudness.max_momentary_lufs, "LUFS") },
    ],
  },
  {
    title: "Peaks",
    rows: [
      { label: "True peak", value: (a) => formatDb(a.levels.true_peak_dbtp, "dBTP") },
      { label: "Sample peak", value: (a) => formatDb(a.levels.sample_peak_dbfs, "dBFS") },
      {
        label: "Clipping",
        value: (a) =>
          a.clipping.has_clipping
            ? `${a.clipping.clipped_samples} samples, ${a.clipping.intersample_overs} overs`
            : `None (${a.clipping.intersample_overs} overs)`,
      },
    ],
  },
  {
    title: "Dynamics",
    rows: [
      { label: "Peak to loudness (PLR)", value: (a) => fmt(a.levels.plr_db, "dB") },
      { label: "Peak to short-term (PSR)", value: (a) => fmt(a.levels.psr_db, "dB") },
      { label: "Crest factor", value: (a) => fmt(a.levels.crest_factor_db, "dB") },
      { label: "RMS", value: (a) => formatDb(a.levels.rms_dbfs, "dBFS") },
    ],
  },
  {
    title: "Stereo",
    rows: [
      {
        label: "Correlation",
        value: (a) => (a.stereo.is_mono ? "Mono" : a.stereo.correlation.toFixed(2)),
      },
      {
        label: "Lowest correlation",
        value: (a) => (a.stereo.is_mono ? "n/a" : a.stereo.min_window_correlation.toFixed(2)),
      },
      { label: "Side to mid", value: (a) => formatDb(a.stereo.side_to_mid_db) },
      { label: "Balance (L/R)", value: (a) => formatDb(a.stereo.balance_db) },
    ],
  },
  {
    title: "Tone",
    rows: [
      { label: "Spectral centroid", value: (a) => formatHz(a.spectrum.centroid_hz) },
      { label: "Rolloff", value: (a) => formatHz(a.spectrum.rolloff_hz) },
      { label: "Tilt", value: (a) => fmt(a.spectrum.tilt_db_per_octave, "dB/oct") },
    ],
  },
];

function loudnessNote(lufs: number, target: number): string {
  const diff = lufs - target;
  if (Math.abs(diff) < 0.5) return "Within 0.5 LU of the target";
  return `${Math.abs(diff).toFixed(1)} LU ${diff > 0 ? "louder" : "quieter"} than the target`;
}

function peakNote(tp: number, ceiling: number): ReactNode {
  const diff = tp - ceiling;
  if (diff > 0) {
    return (
      <span className="ms-warn">
        <Icon name="alert" size={14} /> {diff.toFixed(1)} dB over the ceiling
      </span>
    );
  }
  return `${Math.abs(diff).toFixed(1)} dB under the ceiling`;
}

/**
 * Measurements of the A and B versions, read only from render analyses. The live mix has
 * no measurement: it needs a rendered preview first.
 */
export function Measurements({
  versions,
  settings,
  onRenderPreview,
  rendering,
}: MeasurementsProps) {
  const measured = versions.filter(
    (v): v is MeasuredVersion & { analysis: AnalysisReport } => v.analysis !== null,
  );

  if (measured.length === 0) {
    return (
      <EmptyState title="Render a preview to measure" icon="gauge">
        <p className="muted small">
          Loudness, peaks, spectrum, and stereo are measured from a rendered file with every effect
          applied. The live mix is not measured.
        </p>
        <Button
          variant="primary"
          size="sm"
          icon="disc"
          loading={rendering}
          onClick={onRenderPreview}
        >
          {rendering ? "Rendering..." : "Render a preview"}
        </Button>
      </EmptyState>
    );
  }

  const lufsMarkers = measured.flatMap((v) =>
    v.analysis.loudness.integrated_lufs === null
      ? []
      : [{ side: v.side, value: v.analysis.loudness.integrated_lufs }],
  );
  const peakMarkers = measured.map((v) => ({
    side: v.side,
    value: v.analysis.levels.true_peak_dbtp,
  }));
  const series: SpectrumSeries[] = measured.map((v) => ({
    side: v.side,
    key: v.option?.key ?? v.side,
    label: v.option ? versionLabel(v.option) : v.side,
    spectrum: v.analysis.spectrum,
  }));
  const unmeasured = versions.filter((v) => v.analysis === null && v.option);

  return (
    <div className="ms-measure">
      {unmeasured.map((v) => (
        <p key={v.side} className="ms-callout small">
          <Icon name="info" size={15} />
          <span>
            <strong>{v.side}</strong> ({versionLabel(v.option!)}) is not measured.{" "}
            {v.option!.render
              ? "Its analysis is missing."
              : "The live mix has no measurement: render a preview to measure it."}
          </span>
        </p>
      ))}

      <section className="ms-card" aria-labelledby="ms-loudness">
        <header className="ms-card-head">
          <h3 id="ms-loudness" className="panel-title">
            <Icon name="gauge" size={15} /> Integrated loudness
          </h3>
          <span className="panel-hint tech">Target {settings.target_lufs.toFixed(1)} LUFS</span>
        </header>
        <Scale
          label="Integrated loudness"
          min={-30}
          max={-4}
          target={settings.target_lufs}
          targetLabel={`${settings.target_lufs}`}
          markers={lufsMarkers}
        />
        <div className="ms-readouts">
          {measured.map((v) => (
            <Readout
              key={v.side}
              side={v.side}
              value={fmt(v.analysis.loudness.integrated_lufs, "LUFS")}
              note={
                v.analysis.loudness.integrated_lufs === null
                  ? "Too quiet to measure"
                  : loudnessNote(v.analysis.loudness.integrated_lufs, settings.target_lufs)
              }
            />
          ))}
        </div>
      </section>

      <section className="ms-card" aria-labelledby="ms-peak">
        <header className="ms-card-head">
          <h3 id="ms-peak" className="panel-title">
            <Icon name="activity" size={15} /> True peak
          </h3>
          <span className="panel-hint tech">
            Ceiling {settings.true_peak_ceiling_db.toFixed(1)} dBTP
          </span>
        </header>
        <Scale
          label="True peak"
          min={-12}
          max={3}
          target={settings.true_peak_ceiling_db}
          targetLabel={`${settings.true_peak_ceiling_db}`}
          overTarget
          markers={peakMarkers}
        />
        <div className="ms-readouts">
          {measured.map((v) => (
            <Readout
              key={v.side}
              side={v.side}
              value={formatDb(v.analysis.levels.true_peak_dbtp, "dBTP")}
              note={peakNote(v.analysis.levels.true_peak_dbtp, settings.true_peak_ceiling_db)}
            />
          ))}
        </div>
      </section>

      <section className="ms-card" aria-labelledby="ms-spectrum">
        <header className="ms-card-head">
          <h3 id="ms-spectrum" className="panel-title">
            <Icon name="waves" size={15} /> Spectrum
          </h3>
          <span className="ms-legend">
            {series.map((s) => (
              <span key={s.side} className="ms-legend-item" data-side={s.side}>
                <span className="ms-legend-swatch" aria-hidden="true" />
                {s.side}
              </span>
            ))}
          </span>
        </header>
        <SpectrumChart series={series} />
        <p className="panel-hint">Relative band levels, dB. Frequency on a log scale.</p>
      </section>

      <section className="ms-card" aria-labelledby="ms-details">
        <header className="ms-card-head">
          <h3 id="ms-details" className="panel-title">
            <Icon name="list" size={15} /> Details
          </h3>
        </header>
        <table className="ms-table">
          <thead>
            <tr>
              <th scope="col">
                <span className="visually-hidden">Measurement</span>
              </th>
              {versions.map((v) => (
                <th key={v.side} scope="col">
                  <span className="ms-side-badge" data-side={v.side}>
                    {v.side}
                  </span>
                </th>
              ))}
            </tr>
          </thead>
          {GROUPS.map((group) => (
            <tbody key={group.title}>
              <tr className="ms-table-group">
                <th scope="rowgroup" colSpan={versions.length + 1}>
                  {group.title}
                </th>
              </tr>
              {group.rows.map((row) => (
                <tr key={row.label}>
                  <th scope="row">{row.label}</th>
                  {versions.map((v) => (
                    <td key={v.side} className="tech">
                      {v.analysis ? row.value(v.analysis) : "—"}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          ))}
        </table>
      </section>

      <p className="ms-honest small">
        <Icon name="info" size={14} />
        Measurements describe the file, not how good it sounds. Trust your ears, and compare at
        matched loudness.
      </p>
    </div>
  );
}
