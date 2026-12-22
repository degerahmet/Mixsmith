import { describe, expect, it } from "vitest";

import { FakeMastering, report } from "../../test/fakeMastering";
import {
  changedFields,
  comparisonSides,
  loudnessTrims,
  regionLoudness,
  shownCandidate,
  sideLoudness,
  valueAt,
} from "./compare";

describe("loudness matching", () => {
  it("turns louder sides down and never turns anything up", () => {
    const trims = loudnessTrims({ source: -20, master: -14, reference: -9 })!;
    expect(trims).toEqual({ source: 0, master: -6, reference: -11 });
    expect(Math.max(...Object.values(trims))).toBe(0);
  });

  it("is unavailable without two measured sides", () => {
    expect(loudnessTrims({ source: -20 })).toBeNull();
    expect(loudnessTrims({ source: -20, master: null })).toBeNull();
  });

  it("matches a region preview against the same stretch of the original", () => {
    const fake = new FakeMastering();
    const source = report(-20);
    source.timeline = [
      { time_seconds: 5, short_term_lufs: -30 },
      { time_seconds: 25, short_term_lufs: -18 },
      { time_seconds: 40, short_term_lufs: -30 },
    ];
    fake.item!.source_analysis = source;
    const candidate = fake.candidate({
      start_seconds: 20,
      duration_seconds: 15,
      analysis: report(-14, 15),
    });
    const sides = comparisonSides("p", fake.item!, candidate, null);
    const loudness = sideLoudness(sides, candidate);
    expect(loudness.source).toBeCloseTo(-18);
    expect(loudness.master).toBeCloseTo(-14);
    expect(sides[1]!.playback).toMatchObject({ offset: 20, duration: 15 });
  });

  it("averages loudness as power and needs a whole window", () => {
    const measured = report(null);
    measured.timeline = [
      { time_seconds: 3, short_term_lufs: -20 },
      { time_seconds: 4, short_term_lufs: -10 },
    ];
    expect(regionLoudness(measured, 0, 10)).toBeCloseTo(-12.6, 1);
    expect(regionLoudness(measured, 0, 2)).toBeNull();
  });
});

it("shows the newest finished master until another is picked", () => {
  const fake = new FakeMastering();
  fake.candidate();
  fake.candidate();
  fake.candidate({ status: "running", analysis: null });
  const { candidates } = fake.item!;
  expect(shownCandidate(candidates, null)?.id).toBe("cand2");
  expect(shownCandidate(candidates, "cand1")?.id).toBe("cand1");
  expect(shownCandidate([], null)).toBeNull();
});

it("sends only the effect fields that changed", () => {
  expect(
    changedFields(
      { type: "eq", enabled: true, bands: [1] },
      { type: "eq", enabled: true, bands: [2] },
    ),
  ).toEqual({ bands: [2] });
});

it("reads chart values at a moment, with gaps left empty", () => {
  const points: [number, number | null][] = [
    [0, -10],
    [1, null],
    [2, -8],
  ];
  expect(valueAt(points, 0.5)).toBe(-10);
  expect(valueAt(points, 1.2)).toBeNull();
  expect(valueAt(points, 2.5)).toBe(-8);
  expect(valueAt(points, 9)).toBeNull();
  expect(valueAt([], 1)).toBeNull();
});
