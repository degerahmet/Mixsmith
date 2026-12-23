import { type ReactNode, useState } from "react";

import { formatDb, formatHz, formatTime } from "../../audio/format";
import { errorMessage } from "../../api/client";
import type { AnalysisReport, ProjectSettings, Render, Spectrum, Track } from "../../api/types";
import { formatDate } from "../../format";
import { EmptyState, ErrorMessage, Loading } from "../Status";
import { Button } from "../ui/Button";
import { Checkbox } from "../ui/Controls";
import { Icon } from "../ui/Icon";
import { TabPanel, Tabs } from "../ui/Tabs";

const SPECTRUM_FLOOR = -90;

function SpectrumChart({ spectrum }: { spectrum: Spectrum }) {
  const bands = spectrum.bands;
  if (bands.length === 0) return null;
  const top = Math.max(-6, ...bands.map((band) => band.level_db));
  const range = top - SPECTRUM_FLOOR;
  const width = 100 / bands.length;
  const labels = [100, 1000, 10_000];
  const position = (hz: number) => {
    const first = Math.log10(bands[0]!.center_hz);
    const last = Math.log10(bands[bands.length - 1]!.center_hz);
    return ((Math.log10(hz) - first) / (last - first)) * (100 - width) + width / 2;
  };
  return (
    <figure className="spectrum">
      <svg
        viewBox="0 0 100 40"
        preserveAspectRatio="none"
        role="img"
        aria-labelledby="spectrum-caption"
      >
        {bands.map((band, index) => {
          const height = Math.max(0, ((band.level_db - SPECTRUM_FLOOR) / range) * 40);
          return (
            <rect
              key={band.center_hz}
              x={index * width + width * 0.12}
              y={40 - height}
              width={width * 0.76}
              height={height}
              className="spectrum-bar"
            >
              <title>{`${formatHz(band.center_hz)}: ${formatDb(band.level_db, "dBFS")}`}</title>
            </rect>
          );
        })}
      </svg>
      <div className="spectrum-axis" aria-hidden="true">
        {labels
          .filter((hz) => hz >= bands[0]!.center_hz && hz <= bands[bands.length - 1]!.center_hz)
          .map((hz) => (
            <span key={hz} style={{ left: `${position(hz)}%` }}>
              {formatHz(hz)}
            </span>
          ))}
      </div>
      <figcaption id="spectrum-caption" className="panel-hint">
        ⅓-octave spectrum · centroid {formatHz(spectrum.centroid_hz)} · tilt{" "}
        {spectrum.tilt_db_per_octave.toFixed(1)} dB/oct
      </figcaption>
    </figure>
  );
}

interface Warning {
  id: string;
  text: string;
}

function warnings(report: AnalysisReport, settings: ProjectSettings, isMix: boolean): Warning[] {
  const list: Warning[] = [];
  const { clipping, levels, stereo, loudness } = report;
  if (clipping.has_clipping) {
    const first = clipping.events[0];
    list.push({
      id: "clip",
      text: `Clipping: ${clipping.clip_events} passages, ${clipping.clipped_samples} samples${
        first ? `, first at ${formatTime(first.start_seconds)}` : ""
      }.`,
    });
  }
  if (clipping.intersample_overs > 0) {
    list.push({
      id: "overs",
      text: `${clipping.intersample_overs} inter-sample overs above 0 dBTP.`,
    });
  }
  if (isMix && levels.true_peak_dbtp > settings.true_peak_ceiling_db) {
    list.push({
      id: "ceiling",
      text: `True peak ${formatDb(levels.true_peak_dbtp, "dBTP")} is above the ${formatDb(
        settings.true_peak_ceiling_db,
        "dBTP",
      )} ceiling.`,
    });
  }
  if (stereo.channels > 1 && stereo.correlation < 0) {
    list.push({
      id: "phase",
      text: `Negative stereo correlation (${stereo.correlation.toFixed(2)}).`,
    });
  }
  if (Math.abs(levels.dc_offset) > 0.005) {
    list.push({ id: "dc", text: `DC offset of ${levels.dc_offset.toFixed(4)}.` });
  }
  if (report.silence.is_silent || loudness.integrated_lufs === null) {
    list.push({ id: "silent", text: "Too quiet or too short to measure loudness." });
  }
  return list;
}

function Stat({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="stat" title={hint}>
      <dt>{label}</dt>
      <dd className="tech">{value}</dd>
    </div>
  );
}

function Report({
  report,
  settings,
  isMix,
}: {
  report: AnalysisReport;
  settings: ProjectSettings;
  isMix: boolean;
}) {
  const { loudness, levels } = report;
  const found = warnings(report, settings, isMix);
  return (
    <div className="analysis-report">
      <dl className="stats">
        <Stat
          label="Integrated"
          value={formatDb(loudness.integrated_lufs, "LUFS")}
          hint={isMix ? `Target ${settings.target_lufs} LUFS` : undefined}
        />
        <Stat label="True peak" value={formatDb(levels.true_peak_dbtp, "dBTP")} />
        <Stat label="Range (LRA)" value={formatDb(loudness.loudness_range_lu, "LU")} />
        <Stat
          label="PLR"
          value={formatDb(levels.plr_db, "dB")}
          hint="Peak to loudness ratio: true peak minus integrated loudness"
        />
        <Stat
          label="Crest"
          value={formatDb(levels.crest_factor_db, "dB")}
          hint="Sample peak over RMS"
        />
        <Stat label="Short-term max" value={formatDb(loudness.max_short_term_lufs, "LUFS")} />
      </dl>
      {found.length > 0 ? (
        <ul className="warnings" aria-label="Warnings">
          {found.map((warning) => (
            <li key={warning.id} className="warning">
              <Icon name="alert" size={14} />
              <span>
                <span className="visually-hidden">Warning: </span>
                {warning.text}
              </span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="ok-note">
          <Icon name="check-circle" size={14} />
          No clipping, inter-sample overs, or phase problems found.
        </p>
      )}
      <SpectrumChart spectrum={report.spectrum} />
    </div>
  );
}

interface AnalysisPanelProps {
  settings: ProjectSettings;
  selected: Track | undefined;
  trackAnalysis: {
    data?: AnalysisReport;
    isPending: boolean;
    isFetching: boolean;
    error: Error | null;
    refetch: () => unknown;
  };
  processed: boolean;
  onProcessedChange: (processed: boolean) => void;
  mixRender: Render | undefined;
  activeMixRender: Render | undefined;
  analyzeError: Error | null;
  /** What the Song tab shows. */
  song: ReactNode;
  onAnalyzeMix: () => void;
}

export function AnalysisPanel({
  settings,
  selected,
  trackAnalysis,
  processed,
  onProcessedChange,
  mixRender,
  activeMixRender,
  analyzeError,
  onAnalyzeMix,
  song,
}: AnalysisPanelProps) {
  const [tab, setTab] = useState<"track" | "mix" | "song">("track");

  return (
    <div className="analysis">
      <Tabs
        value={tab}
        onValueChange={setTab}
        label="What to analyze"
        size="sm"
        className="analysis-tabs"
        items={[
          { value: "track", label: "Track", icon: "audio-lines" },
          { value: "mix", label: "Mix", icon: "headphones" },
          { value: "song", label: "Song", icon: "music" },
        ]}
      >
        <TabPanel value="track" className="analysis-body">
          {!selected ? (
            <EmptyState title="Select a track" icon="audio-lines">
              <p className="muted">Click a track name to measure it.</p>
            </EmptyState>
          ) : (
            <>
              <div className="row row-between analysis-subhead">
                <span className="analysis-subject type-track">{selected.name}</span>
                <Checkbox
                  checked={processed}
                  onCheckedChange={onProcessedChange}
                  label="After effects and fader"
                />
              </div>
              {trackAnalysis.isPending ? (
                <Loading label="Measuring" />
              ) : trackAnalysis.error ? (
                <ErrorMessage
                  message={errorMessage(trackAnalysis.error)}
                  onRetry={trackAnalysis.refetch}
                />
              ) : trackAnalysis.data ? (
                <Report report={trackAnalysis.data} settings={settings} isMix={false} />
              ) : null}
            </>
          )}
        </TabPanel>
        <TabPanel value="mix" className="analysis-body">
          <div className="row row-between analysis-subhead">
            <span className="panel-hint">
              {mixRender
                ? `From the ${mixRender.kind} rendered ${formatDate(mixRender.created_at)}`
                : "Measured from a rendered mix, with every effect applied"}
            </span>
            <Button
              size="sm"
              icon={mixRender ? "refresh" : "gauge"}
              loading={activeMixRender !== undefined}
              onClick={onAnalyzeMix}
            >
              {activeMixRender ? "Rendering..." : mixRender ? "Re-analyze" : "Analyze mix"}
            </Button>
          </div>
          {analyzeError && (
            <p className="form-error" role="alert">
              {errorMessage(analyzeError)}
            </p>
          )}
          {activeMixRender && !mixRender && <Loading label="Rendering the mix" />}
          {mixRender?.analysis ? (
            <Report report={mixRender.analysis} settings={settings} isMix />
          ) : (
            !activeMixRender && (
              <EmptyState title="No mix measured yet" icon="gauge">
                <p className="muted">
                  Render the session to measure its loudness, true peak, and clipping.
                </p>
              </EmptyState>
            )
          )}
        </TabPanel>
        <TabPanel value="song" className="analysis-body">
          {song}
        </TabPanel>
      </Tabs>
    </div>
  );
}
