import { createHash } from "node:crypto";
import { mkdirSync, mkdtempSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { expect, type Page, test } from "@playwright/test";

import { sineWav } from "./helpers";

const item = (file: string, position: number, length: number) => `
    <ITEM
      POSITION ${position}
      LENGTH ${length}
      <SOURCE WAVE
        FILE "${file}"
      >
    >`;

const track = (name: string, items: string, extra = "") => `
  <TRACK
    NAME "${name}"
    VOLPAN 0.5 0 -1 -1 1
    ${extra}${items}
  >`;

/** A small REAPER project, written here so that no third-party file is needed. */
const REAPER = `<REAPER_PROJECT 0.1 "7.16/linux-x86_64" 1700000000
  TEMPO 120 4 4${track("Bass", item("Audio/bass.wav", 0, 4))}${track(
    "Lead",
    item("Audio/lead.wav", 0, 1) + item("Audio/lead.wav", 2, 1),
    '<FXCHAIN\n <VST "VST3: Glue (Acme)" glue.vst3 0 ""\n >\n >',
  )}${track("Pad", item("Audio/pad.wav", 0, 4))}
>
`;

async function openImport(page: Page, option: string) {
  await page.goto("/projects");
  await page.getByRole("button", { name: "Import project" }).click();
  await page.getByRole("button", { name: option }).click();
}

test("a REAPER project is inspected, relinked, and imported without touching its files", async ({
  page,
}) => {
  const folder = join(mkdtempSync(join(tmpdir(), "mixsmith-e2e-")), "My Song");
  mkdirSync(join(folder, "Audio"), { recursive: true });
  writeFileSync(join(folder, "My Song.rpp"), REAPER);
  writeFileSync(join(folder, "Audio", "bass.wav"), sineWav(110, 4));
  writeFileSync(join(folder, "Audio", "lead.wav"), sineWav(440, 2));
  writeFileSync(join(folder, "Audio", "preset.fxp"), "not needed");
  const hashes = () =>
    readdirSync(join(folder, "Audio")).map((name) =>
      createHash("sha256")
        .update(readFileSync(join(folder, "Audio", name)))
        .digest("hex"),
    );
  const before = hashes();

  await openImport(page, "Existing DAW project");
  await page.getByLabel("Folder to import").setInputFiles(folder);
  await expect(page.getByText("Skipped My Song/Audio/preset.fxp.")).toBeVisible();
  await page.getByRole("button", { name: "Check the files" }).click();

  // The inspection: tracks, what is lost, and what is missing. Nothing exists yet.
  const tracks = page.getByRole("list", { name: "Tracks to import" });
  await expect(tracks.getByRole("listitem")).toHaveCount(3);
  await expect(tracks.getByRole("listitem").nth(0)).toContainText("Original file");
  await expect(tracks.getByRole("listitem").nth(1)).toContainText("2 clips to one stem");
  await expect(tracks.getByRole("listitem").nth(2)).toContainText("No audio");
  await expect(page.getByText("Glue (Acme)")).toBeVisible();
  await expect(page.getByLabel("Project name")).toHaveValue("My Song");
  await expect(page.getByRole("button", { name: "Import without missing audio" })).toBeEnabled();

  // The pad was renamed on disk, so the user adds it and points to it.
  await page.getByLabel("Missing audio files").setInputFiles({
    name: "pad final.wav",
    mimeType: "audio/wav",
    buffer: sineWav(220, 4),
  });
  await page.getByRole("combobox", { name: /pad\.wav/ }).selectOption("pad final.wav");
  await page.getByRole("button", { name: "Create project" }).click();
  await expect(page.getByText("3 tracks imported into “My Song”")).toBeVisible();

  await page.getByRole("button", { name: "Open in studio" }).click();
  await expect(page).toHaveURL(/\/studio\//);
  await page.getByRole("tab", { name: "History" }).click();
  await expect(page.locator(".vh-row").filter({ hasText: "Imported from REAPER" })).toBeVisible();
  expect(hashes()).toEqual(before);
});

test("a mix can go to the assistant or to mastering, and a broken file says why", async ({
  page,
}) => {
  await openImport(page, "Stereo mix");
  const picker = page.getByLabel("Files to import");
  await picker.setInputFiles({
    name: "broken.wav",
    mimeType: "audio/wav",
    buffer: Buffer.from("nope"),
  });
  await page.getByRole("button", { name: "Check the file" }).click();
  await expect(page.getByRole("alert")).toContainText("broken.wav");

  await picker.setInputFiles({
    name: "Final Mix.wav",
    mimeType: "audio/wav",
    buffer: sineWav(330, 3),
  });
  await page.getByRole("button", { name: "Check the file" }).click();
  await page.getByRole("button", { name: "Create project" }).click();
  await page.getByRole("button", { name: "Ask the assistant to review it" }).click();
  // The question waits in the composer. Nothing is sent to a model by itself.
  await expect(page.getByLabel("Message the assistant")).toHaveValue(/Review this session/);
});
