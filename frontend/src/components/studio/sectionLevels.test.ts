import { expect, it } from "vitest";

import type { LevelChange } from "../../api/types";
import { sectionLevel, withSectionLevel } from "./sectionLevels";

const change = (start_seconds: number, end_seconds: number, gain_db: number): LevelChange => ({
  start_seconds,
  end_seconds,
  gain_db,
  fade_seconds: 0.05,
});

it("replaces what a section had and keeps the rest", () => {
  const old = [change(0, 10, -3), change(20, 30, 2)];
  expect(withSectionLevel(old, change(5, 25, 4))).toEqual([
    change(0, 5, -3),
    change(5, 25, 4),
    change(25, 30, 2),
  ]);
  expect(withSectionLevel(old, change(20, 30, 0))).toEqual([change(0, 10, -3)]);
});

it("reads the level of a section only when the change covers it", () => {
  const section = { name: "Chorus", start_seconds: 20, end_seconds: 30 };
  expect(sectionLevel([change(20, 30.001, 2)], section)).toBe(2);
  expect(sectionLevel([change(20, 25, 2)], section)).toBe(0);
});
