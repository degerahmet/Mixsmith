import { expect, type Page, test } from "@playwright/test";

import {
  blockLevels,
  createProject,
  largestStep,
  recordOutput,
  renderMix,
  startRecording,
  stopRecording,
  type TestProject,
  toneLevel,
} from "./helpers";

const VOCAL = 440;
const BASS = 110;

/** The fastest change of a sine at this level, with room for resampling. */
const slope = (hz: number, amplitude: number, rate: number) =>
  ((2 * Math.PI * hz) / rate) * amplitude;

async function openMastering(page: Page, project: TestProject) {
  await recordOutput(page);
  await page.goto(`/studio/${project.id}/master?view=mixes`);
}

test("switching A and B is gapless, in sync, and plays the chosen version", async ({
  page,
  request,
}) => {
  const project = await createProject(request, "A/B test");
  // Version one: both stems. Version two: no bass.
  await renderMix(request, project);
  await request.patch(`/api/projects/${project.id}/tracks/${project.tracks[1]!.id}`, {
    data: { mute: true },
  });
  await renderMix(request, project);

  await openMastering(page, project);
  const history = page.locator(".ms-history-row");
  await expect(history).toHaveCount(3);
  // Newest first after the live mix: row 1 is without bass, row 2 has it.
  await history
    .nth(2)
    .getByRole("button", { name: / as A$/ })
    .click();
  await history
    .nth(1)
    .getByRole("button", { name: / as B$/ })
    .click();
  const a = page.locator('.ms-ab-card[data-side="A"]');
  const b = page.locator('.ms-ab-card[data-side="B"]');
  await a.click();
  await expect(a).toHaveAttribute("aria-pressed", "true");
  await page.locator(".gt-play").click();
  await page.waitForTimeout(800);

  await startRecording(page);
  await page.waitForTimeout(700);
  await b.click();
  await expect(b).toHaveAttribute("aria-pressed", "true");
  await page.waitForTimeout(700);
  await a.click();
  await page.waitForTimeout(700);
  const { samples, rate } = await stopRecording(page);

  const edge = Math.round(rate * 0.3);
  const first = samples.slice(0, edge);
  const last = samples.slice(-edge);
  const levels = blockLevels(samples, 512);
  const quietest = levels.indexOf(Math.min(...levels));
  expect(toneLevel(first, rate, BASS)).toBeGreaterThan(0.05);
  expect(toneLevel(last, rate, BASS)).toBeGreaterThan(0.05);
  // Somewhere in the middle the bass is gone, but the vocal never stops.
  const middle = samples.slice(quietest * 512, quietest * 512 + 4096);
  expect(toneLevel(middle, rate, BASS)).toBeLessThan(0.02);
  const vocal = toneLevel(first, rate, VOCAL);
  for (let i = 0; i + 4096 <= samples.length; i += 2048) {
    expect(toneLevel(samples.slice(i, i + 4096), rate, VOCAL)).toBeGreaterThan(vocal * 0.85);
  }
  expect(largestStep(samples)).toBeLessThan(slope(VOCAL, vocal, rate) * 1.6);
});

test("a loop repeats without a gap and can be turned off", async ({ page, request }) => {
  const project = await createProject(request, "Loop test", [{ name: "tone", hz: 400 }]);
  await recordOutput(page);
  await page.goto(`/studio/${project.id}`);
  const ruler = page.locator(".ruler-lane");
  const box = (await ruler.boundingBox())!;
  // 40 px per second: loop from second 1 to second 2, a whole number of cycles.
  await page.mouse.move(box.x + 40, box.y + 8);
  await page.mouse.down();
  await page.mouse.move(box.x + 60, box.y + 8);
  await page.mouse.move(box.x + 80, box.y + 8);
  await page.mouse.up();
  await expect(page.getByRole("button", { name: /Looping 0:01 to 0:02/ })).toBeVisible();

  await page.locator(".gt-play").click();
  await page.waitForTimeout(1200);
  await startRecording(page);
  await page.waitForTimeout(2600);
  const { samples, rate } = await stopRecording(page);
  // Only the 5 ms edge fades at each seam: no 512-sample block may go quiet.
  const levels = blockLevels(samples, 1024);
  const typical = [...levels].sort((x, y) => x - y)[Math.floor(levels.length / 2)]!;
  expect(Math.min(...levels)).toBeGreaterThan(typical * 0.6);
  expect(largestStep(samples)).toBeLessThan(slope(400, typical * Math.SQRT2, rate) * 1.6);
  const position = page.getByRole("slider", { name: "Playback position" });
  expect(Number(await position.getAttribute("aria-valuenow"))).toBeLessThanOrEqual(2);

  await page.getByRole("button", { name: /Looping/ }).click();
  await expect
    .poll(async () => Number(await position.getAttribute("aria-valuenow")))
    .toBeGreaterThan(2);
});

test("playback goes on across pages, panels, and Agent Only", async ({ page, request }) => {
  const project = await createProject(request, "Continuity test", undefined, 40);
  await recordOutput(page);
  await page.goto(`/studio/${project.id}`);
  await page.locator(".gt-play").click();
  await page.waitForTimeout(1500);
  await startRecording(page);

  await page.locator(".sidebar a[href='/settings'], nav a[href='/settings']").first().click();
  await expect(page.getByRole("heading", { name: "Settings", level: 1 })).toBeVisible();
  await page.goBack();
  await expect(page.locator(".studio")).toBeVisible();
  await page.locator("[data-separator]").first().focus();
  await page.keyboard.press("ArrowRight");
  await page.waitForTimeout(500);

  const { samples, rate } = await stopRecording(page);
  expect(samples.length).toBeGreaterThan(rate / 2);
  const levels = blockLevels(samples, 2048);
  expect(Math.min(...levels)).toBeGreaterThan(Math.max(...levels) * 0.5);
  await expect(page.locator(".global-transport")).toHaveAttribute("data-playing", "true");
});

test("a level per section is set in the studio and heard without a click", async ({
  page,
  request,
}) => {
  const project = await createProject(request, "Automation test", [{ name: "tone", hz: 400 }], 12);
  const base = `/api/projects/${project.id}`;
  await request.put(`${base}/sessions/${project.sessionId}/sections`, {
    data: {
      sections: [
        { name: "Verse", start_seconds: 0, end_seconds: 3 },
        { name: "Chorus", start_seconds: 3, end_seconds: 12 },
      ],
    },
  });
  await recordOutput(page);
  await page.goto(`/studio/${project.id}`);
  await page.getByRole("tab", { name: "Effects" }).click();
  await page.getByText("Level by section").click();
  const level = page.getByRole("slider", { name: "Level in Chorus" });
  await level.focus();
  await level.press("Home");
  const saved = async () => {
    const track = await request.get(`${base}/tracks/${project.tracks[0]!.id}`);
    return ((await track.json()) as { automation: object[] }).automation;
  };
  await expect
    .poll(saved)
    .toMatchObject([{ start_seconds: 3, end_seconds: 12, gain_db: -24, fade_seconds: 0.05 }]);
  await expect(page.locator(".level-line")).toBeAttached();

  await page.locator(".gt-play").click();
  await page.waitForTimeout(1200);
  await startRecording(page);
  await page.waitForTimeout(3200);
  const { samples, rate } = await stopRecording(page);
  const levels = blockLevels(samples, 2048);
  const drop = 20 * Math.log10(levels.at(-3)! / levels[2]!);
  expect(drop).toBeGreaterThan(-24.5);
  expect(drop).toBeLessThan(-23.5);
  expect(largestStep(samples)).toBeLessThan(slope(400, levels[2]! * Math.SQRT2, rate) * 1.1);

  // An edit is heard at once, in the pass that already plays.
  await level.press("End");
  await page.waitForTimeout(400);
  await startRecording(page);
  await page.waitForTimeout(500);
  const louder = await stopRecording(page);
  const raised = 20 * Math.log10(blockLevels(louder.samples, 2048)[2]! / levels[2]!);
  expect(raised).toBeGreaterThan(11.5);
  await page.locator(".gt-play").click();
});
