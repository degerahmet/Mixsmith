import { describe, expect, it } from "vitest";

import type { NamedSection } from "../../api/types";
import { canSplitAt, joinToPrevious, moveStart, renameSection, splitAt } from "./songSections";

const SONG: NamedSection[] = [
  { name: "A", start_seconds: 0, end_seconds: 10 },
  { name: "B", start_seconds: 10, end_seconds: 20 },
  { name: "A 2", start_seconds: 20, end_seconds: 30 },
];
const spans = (sections: NamedSection[]) =>
  sections.map((s) => [s.name, s.start_seconds, s.end_seconds]);

describe("song sections", () => {
  it("keeps names unique", () => {
    expect(renameSection(SONG, 1, " Chorus ")[1]!.name).toBe("Chorus");
    expect(renameSection(SONG, 1, "a")[1]!.name).toBe("a 3");
    expect(renameSection(SONG, 1, "b")[1]!.name).toBe("b");
  });

  it("moves a start together with the end before it, within its neighbors", () => {
    expect(spans(moveStart(SONG, 1, 12.3456))).toEqual([
      ["A", 0, 12.346],
      ["B", 12.346, 20],
      ["A 2", 20, 30],
    ]);
    expect(moveStart(SONG, 1, -5)[1]!.start_seconds).toBe(0.5);
    expect(moveStart(SONG, 1, 99)[1]!.start_seconds).toBe(19.5);
  });

  it("leaves a gap before a section alone", () => {
    const gap = [{ ...SONG[0]!, end_seconds: 5 }, SONG[1]!];
    expect(moveStart(gap, 1, 8)[0]!.end_seconds).toBe(5);
    expect(moveStart(gap, 1, 3)[0]!.end_seconds).toBe(3);
  });

  it("splits a section, but not at its edges", () => {
    expect(spans(splitAt(SONG, 15))).toEqual([
      ["A", 0, 10],
      ["B", 10, 15],
      ["B 2", 15, 20],
      ["A 2", 20, 30],
    ]);
    expect(canSplitAt(SONG, 10.2)).toBe(false);
    expect(splitAt(SONG, 10.2)).toBe(SONG);
    expect(canSplitAt(SONG, 45)).toBe(false);
  });

  it("joins a section to the one before", () => {
    expect(spans(joinToPrevious(SONG, 1))).toEqual([
      ["A", 0, 20],
      ["A 2", 20, 30],
    ]);
    expect(joinToPrevious(SONG, 0)).toBe(SONG);
  });
});
