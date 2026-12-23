import type { PlaybackVersion } from "../../audio/playback";
import type { Revision } from "../../api/types";

export function revisionName(revision: Revision): string {
  return revision.label ?? `Version ${revision.number}`;
}

/** The version's preview as something the transport can play, if it is rendered. */
export function revisionPlayback(revision: Revision): PlaybackVersion | null {
  const { state, render_id, duration_seconds } = revision.preview;
  if (state !== "ready" || !render_id) return null;
  return {
    kind: "render",
    renderId: render_id,
    label: revisionName(revision),
    duration: duration_seconds ?? 0,
  };
}

/** True when the version did not continue from the entry before it: a branch or a restore. */
export function startsBranch(revision: Revision): boolean {
  return revision.parent_number !== null && revision.parent_number !== revision.number - 1;
}

const METRIC_LABELS: Record<string, { label: string; unit: string }> = {
  integrated_lufs: { label: "Integrated loudness", unit: "LUFS" },
  loudness_range_lu: { label: "Loudness range", unit: "LU" },
  true_peak_dbtp: { label: "True peak", unit: "dBTP" },
  sample_peak_dbfs: { label: "Sample peak", unit: "dBFS" },
  crest_factor_db: { label: "Crest factor", unit: "dB" },
  plr_db: { label: "Peak to loudness", unit: "dB" },
  clipped_samples: { label: "Clipped samples", unit: "" },
  stereo_correlation: { label: "Stereo correlation", unit: "" },
  duration_seconds: { label: "Length", unit: "s" },
};

export function metricLabel(name: string): string {
  return METRIC_LABELS[name]?.label ?? name;
}

export function formatMetric(name: string, value: number | null, signed = false): string {
  if (value === null) return "n/a";
  const digits = name === "clipped_samples" ? 0 : name === "stereo_correlation" ? 2 : 1;
  const text = value.toFixed(digits);
  const sign = signed && Number(text) > 0 ? "+" : "";
  return `${sign}${text} ${METRIC_LABELS[name]?.unit ?? ""}`.trim();
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024 * 1024) return `${Math.max(0, bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}
