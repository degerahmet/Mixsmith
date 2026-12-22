import { describe, expect, it } from "vitest";

import { isImportable, isProjectFile } from "../../api/imports";
import { fromDrop } from "./chosenFiles";

describe("what an import can use", () => {
  it.each(["Song/song.rpp", "Song/Audio/Kick.WAV", "set.als", "x.dawproject", "stems.zip"])(
    "takes %s",
    (path) => expect(isImportable(path)).toBe(true),
  );
  it.each([
    "notes.txt",
    "Song/.backup/old.rpp",
    "__MACOSX/kick.wav",
    ".DS_Store",
    "clip.mp4",
    "wav",
  ])("leaves out %s", (path) => expect(isImportable(path)).toBe(false));
  it("knows project files whatever the case", () => {
    expect(isProjectFile("SONG.RPP")).toBe(true);
    expect(isProjectFile("song.rpp-bak")).toBe(false);
  });
});

it("reads dropped folders completely, also when the browser returns them in portions", async () => {
  const file = (fullPath: string) => ({
    isFile: true,
    fullPath,
    file: (done: (file: File) => void) => done(new File([""], fullPath.split("/").at(-1)!)),
  });
  const folder = (portions: unknown[][]) => ({
    isFile: false,
    createReader: () => ({
      readEntries: (done: (entries: unknown[]) => void) => done(portions.shift() ?? []),
    }),
  });
  const song = folder([
    [file("/Song/song.rpp")],
    [folder([[file("/Song/Audio/a.wav"), file("/Song/Audio/b.wav")]])],
  ]);
  const data = { items: [{ webkitGetAsEntry: () => song }], files: [] };
  const found = await fromDrop(data as unknown as DataTransfer);
  expect(found.map(({ path }) => path)).toEqual([
    "Song/song.rpp",
    "Song/Audio/a.wav",
    "Song/Audio/b.wav",
  ]);
});
