/** Pure rules of the mastering comparison: what each side plays, and how loud. */
import { masteringUrl } from "../../api/mastering";
import type { Mastering, MasteringCandidate, PremasterReport } from "../../api/masteringTypes";
import type { ComparisonSide } from "../../audio/playback";

export type MasterSide = "source" | "master" | "reference";

export const SIDE_LABELS: Record<MasterSide, string> = {
  source: "Original",
  master: "Mastered",
  reference: "Reference",
};

export interface SideInfo {
  side: MasterSide;
  playback: ComparisonSide;
  report: PremasterReport | null;
}

/**
 * Mean loudness of a stretch, from the 3 second windows that lie fully inside it. Used for
 * region previews, where the file's own integrated value covers a different span than the
 * other side's. Null when no window fits.
 */
export function regionLoudness(report: PremasterReport, start: number, end: number) {
  const values = report.timeline.flatMap((p) =>
    p.short_term_lufs !== null && p.time_seconds - 3 >= start - 0.05 && p.time_seconds <= end + 0.05
      ? [p.short_term_lufs]
      : [],
  );
  if (values.length === 0) return null;
  const power = values.reduce((sum, lufs) => sum + 10 ** (lufs / 10), 0) / values.length;
  return 10 * Math.log10(power);
}

/**
 * Listening trims for a loudness-matched comparison: louder sides come down to the
 * quietest one. Nothing is ever turned up, so nothing can clip. Null when a side has no
 * measured loudness.
 */
export function loudnessTrims(
  loudness: Partial<Record<MasterSide, number | null>>,
): Partial<Record<MasterSide, number>> | null {
  const entries = Object.entries(loudness) as [MasterSide, number | null][];
  if (entries.length < 2 || entries.some(([, value]) => value === null)) return null;
  const quietest = Math.min(...entries.map(([, value]) => value!));
  return Object.fromEntries(entries.map(([side, value]) => [side, quietest - value!]));
}

/** The loudness each side is matched by. */
export function sideLoudness(
  sides: SideInfo[],
  candidate: MasteringCandidate | null,
): Partial<Record<MasterSide, number | null>> {
  const region =
    candidate?.start_seconds != null && candidate.duration_seconds != null
      ? { start: candidate.start_seconds, length: candidate.duration_seconds }
      : null;
  return Object.fromEntries(
    sides.map(({ side, report }) => {
      if (!report) return [side, null];
      if (region && side === "source") {
        return [side, regionLoudness(report, region.start, region.start + region.length)];
      }
      if (region && side === "master") return [side, regionLoudness(report, 0, region.length)];
      return [side, report.base.loudness.integrated_lufs];
    }),
  );
}

/** Every side that has audio, in a fixed order. */
export function comparisonSides(
  projectId: string,
  item: Mastering,
  candidate: MasteringCandidate | null,
  reference: PremasterReport | null,
): SideInfo[] {
  const sides: SideInfo[] = [];
  if (item.source_info) {
    sides.push({
      side: "source",
      report: item.source_analysis,
      playback: {
        key: `original-${item.id}`,
        label: SIDE_LABELS.source,
        url: masteringUrl.source(projectId, item.id),
        duration: item.source_info.duration_seconds,
      },
    });
  }
  if (candidate?.status === "done") {
    sides.push({
      side: "master",
      report: candidate.analysis,
      playback: {
        key: candidate.id,
        label: `Master · ${candidate.name}`,
        url: masteringUrl.candidate(projectId, candidate.id),
        duration: candidate.analysis?.base.duration_seconds ?? candidate.duration_seconds ?? 0,
        offset: candidate.start_seconds ?? 0,
      },
    });
  }
  if (item.reference_file && reference) {
    sides.push({
      side: "reference",
      report: reference,
      playback: {
        key: `reference-${item.reference_file}`,
        label: `Reference · ${item.reference_file}`,
        url: masteringUrl.reference(projectId, item.reference_file),
        duration: reference.base.duration_seconds,
      },
    });
  }
  return sides;
}

/** The candidate to show: the picked one while it exists, else the newest finished one. */
export function shownCandidate(
  candidates: MasteringCandidate[],
  picked: string | null,
): MasteringCandidate | null {
  const newestFirst = [...candidates].sort((a, b) => b.created_at.localeCompare(a.created_at));
  return (
    newestFirst.find((c) => c.id === picked) ?? newestFirst.find((c) => c.status === "done") ?? null
  );
}

/** The fields of `next` that differ from `previous`, as the API takes them. */
export function changedFields(previous: object, next: object): Record<string, unknown> {
  const before = previous as Record<string, unknown>;
  return Object.fromEntries(
    Object.entries(next).filter(
      ([key, value]) => key !== "type" && JSON.stringify(value) !== JSON.stringify(before[key]),
    ),
  );
}

/** The value drawn at a moment: the latest point at or before it. */
export function valueAt(points: [number, number | null][], seconds: number): number | null {
  let low = 0;
  let high = points.length - 1;
  let found = -1;
  while (low <= high) {
    const middle = (low + high) >> 1;
    if (points[middle]![0] <= seconds) {
      found = middle;
      low = middle + 1;
    } else high = middle - 1;
  }
  if (found < 0) return null;
  const last = points.at(-1)![0];
  const gap = points.length > 1 ? (last - points[0]![0]) / (points.length - 1) : 1;
  return seconds > last + gap * 1.5 ? null : points[found]![1];
}

export const CHECK_LABELS = {
  passed: "Checks passed",
  warning: "Check the warnings",
  failed: "Checks failed",
} as const;

export const CHECK_ICONS = {
  passed: "check-circle",
  warning: "alert",
  failed: "error",
  unavailable: "info",
} as const;
