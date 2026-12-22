import { expect, test } from "@playwright/test";

import { blockLevels, createProject, recordOutput, startRecording, stopRecording } from "./helpers";

const decibels = (ratio: number) => 20 * Math.log10(ratio);
const mean = (values: number[]) => values.reduce((sum, v) => sum + v, 0) / values.length;

test("a mix is mastered, compared at matched loudness, and exported", async ({ page, request }) => {
  const project = await createProject(request, "Master test", [
    { name: "vocal", hz: 440, amplitude: 0.08 },
    { name: "bass", hz: 110, amplitude: 0.08 },
  ]);
  const original = async () =>
    (await request.get(`/api/projects/${project.id}/tracks/${project.tracks[0]!.id}/file`)).body();
  const before = await original();

  await recordOutput(page);
  await page.goto(`/studio/${project.id}/master`);
  await page.getByRole("button", { name: "Create a master" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Create master" }).click();
  await page.getByRole("button", { name: "Render master" }).click();
  await expect(page.getByText("The master matches the current settings.")).toBeVisible();

  const sides = page.getByRole("group", { name: "Listen to" });
  const source = sides.getByRole("button", { name: /Original/ });
  const master = sides.getByRole("button", { name: /Mastered/ });
  await expect(page.getByRole("switch", { name: "Match loudness" })).toBeChecked();
  await source.click();
  await page.getByRole("region", { name: "Compare" }).getByRole("button", { name: "Play" }).click();
  await expect(source).toHaveAttribute("aria-pressed", "true");
  await page.waitForTimeout(800);

  await startRecording(page);
  await page.waitForTimeout(700);
  await master.click();
  await expect(master).toHaveAttribute("aria-pressed", "true");
  await page.waitForTimeout(700);
  const { samples } = await stopRecording(page);
  const levels = blockLevels(samples, 2048);
  // No gap, and neither side wins by being louder.
  expect(Math.min(...levels)).toBeGreaterThan(mean(levels) * 0.7);
  expect(Math.abs(decibels(mean(levels.slice(0, 8)) / mean(levels.slice(-8))))).toBeLessThan(1);

  await page.getByRole("tab", { name: "Export" }).click();
  await page.getByRole("button", { name: "Export master" }).click();
  await expect(page.getByText(/Read back and measured/)).toBeVisible();
  const link = await page
    .getByRole("tabpanel", { name: "Export" })
    .getByRole("link")
    .first()
    .getAttribute("href");
  const file = await (await request.get(link!)).body();
  expect(file.toString("latin1", 0, 4)).toBe("RIFF");
  expect(file.length).toBeGreaterThan(12 * 44_100 * 3);
  // The source audio is exactly what was imported.
  expect((await original()).equals(before)).toBe(true);
});
