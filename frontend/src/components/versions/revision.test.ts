import { expect, it } from "vitest";

import type { Revision } from "../../api/types";
import { formatMetric, revisionName, revisionPlayback, startsBranch } from "./revision";

const revision = (change: Partial<Revision>): Revision =>
  ({
    number: 5,
    parent_number: 4,
    label: null,
    preview: { state: "ready", render_id: "r1", duration_seconds: 60 },
    ...change,
  }) as Revision;

it("names a version by its label, else by its number", () => {
  expect(revisionName(revision({}))).toBe("Version 5");
  expect(revisionName(revision({ label: "Louder vocal" }))).toBe("Louder vocal");
});

it("offers playback only for a rendered preview", () => {
  expect(revisionPlayback(revision({}))).toMatchObject({ renderId: "r1", duration: 60 });
  const none = { state: "none", render_id: null } as unknown as Revision["preview"];
  expect(revisionPlayback(revision({ preview: none }))).toBeNull();
});

it("marks versions that did not continue from the one before", () => {
  expect(startsBranch(revision({}))).toBe(false);
  expect(startsBranch(revision({ parent_number: 2 }))).toBe(true);
  expect(startsBranch(revision({ number: 1, parent_number: null }))).toBe(false);
});

it("formats measurements, and never invents a missing one", () => {
  expect(formatMetric("integrated_lufs", -14.04)).toBe("-14.0 LUFS");
  expect(formatMetric("true_peak_dbtp", 0.5, true)).toBe("+0.5 dBTP");
  expect(formatMetric("clipped_samples", 3)).toBe("3");
  expect(formatMetric("loudness_range_lu", null)).toBe("n/a");
});
