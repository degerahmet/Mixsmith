/**
 * Versions of a session for mastering: the live mix, and finished renders of the whole
 * session. Only whole-session renders can be compared in sync with the live mix, because
 * an excerpt starts somewhere else on the timeline.
 */
import { isPlayableRender, type PlaybackVersion } from "../../audio/playback";
import type { AnalysisReport, Render, Track } from "../../api/types";

/** "mix" for the live mix, otherwise a render id. */
export type VersionKey = string;
export const MIX_KEY: VersionKey = "mix";

export type Side = "A" | "B";

export interface VersionOption {
  key: VersionKey;
  /** null for the live mix. */
  render: Render | null;
}

const timeFormat = new Intl.DateTimeFormat(undefined, { timeStyle: "short" });

export function renderKindLabel(render: Render): string {
  return render.kind === "export" ? "Export" : "Preview";
}

/** "Preview · 14:02" */
export function renderLabel(render: Render): string {
  return `${renderKindLabel(render)} · ${timeFormat.format(new Date(render.created_at))}`;
}

export function versionLabel(option: VersionOption): string {
  return option.render ? renderLabel(option.render) : "Original mix";
}

/** A render of the whole session from time zero (not an excerpt). */
export function isWholeSession(render: Render): boolean {
  return render.start_seconds === 0 && render.duration_seconds === null;
}

/** A finished whole-session render that can stand next to the live mix in an A/B. */
export function isComparable(render: Render): boolean {
  return isPlayableRender(render) && isWholeSession(render);
}

export function isActiveRender(render: Render): boolean {
  return render.status === "queued" || render.status === "running";
}

/** Length of the live mix: the end of the last track. */
export function sessionLength(tracks: Track[]): number {
  return tracks.reduce(
    (end, track) => Math.max(end, track.start_offset_seconds + track.duration_seconds),
    0,
  );
}

export function toPlaybackVersion(
  option: VersionOption,
  fallbackDuration: number,
): PlaybackVersion {
  if (!option.render) return { kind: "mix" };
  const render = option.render;
  return {
    kind: "render",
    renderId: render.id,
    label: renderLabel(render),
    duration:
      render.analysis?.duration_seconds ?? fallbackDuration + Math.max(0, render.tail_seconds),
  };
}

/** The version key the shared engine is playing. */
export function playingKey(version: PlaybackVersion): VersionKey {
  return version.kind === "mix" ? MIX_KEY : version.renderId;
}

export function analysisOf(option: VersionOption | undefined): AnalysisReport | null {
  return option?.render?.analysis ?? null;
}

/**
 * Gain offset for a loudness-matched comparison, from the measured integrated loudness of
 * both versions. The louder one is turned down (never boosted, so nothing can clip).
 */
export function loudnessMatch(
  a: AnalysisReport | null,
  b: AnalysisReport | null,
): { side: Side; db: number } | null {
  const la = a?.loudness.integrated_lufs;
  const lb = b?.loudness.integrated_lufs;
  if (la === null || la === undefined || lb === null || lb === undefined) return null;
  const diff = lb - la;
  return diff >= 0 ? { side: "B", db: diff } : { side: "A", db: -diff };
}
