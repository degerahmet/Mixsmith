import { expect, type Page, test } from "@playwright/test";

import {
  createProject,
  largestStep,
  RATE,
  recordOutput,
  startRecording,
  stopRecording,
  toneLevel,
} from "./helpers";

const panelSize = async (page: Page, name: string) => {
  const box = await page.locator(`[data-panel="${name}"], #${name}`).first().boundingBox();
  return { width: Math.round(box!.width), height: Math.round(box!.height) };
};

async function drag(page: Page, label: string, dx: number, dy: number) {
  const box = await page.getByRole("separator", { name: label }).boundingBox();
  const x = box!.x + box!.width / 2;
  const y = box!.y + box!.height / 2;
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x + dx / 2, y + dy / 2, { steps: 5 });
  await page.mouse.move(x + dx, y + dy, { steps: 5 });
  await page.mouse.up();
}

test("separators resize panels with the mouse and keyboard, and the layout is kept", async ({
  page,
  request,
}) => {
  const project = await createProject(request, "Layout test");
  await page.goto(`/studio/${project.id}`);
  await expect(page.getByRole("separator", { name: "Resize channels and editor" })).toBeAttached();
  await page.waitForTimeout(500);
  const before = await panelSize(page, "channels");
  await drag(page, "Resize channels and editor", 90, 0);
  const wider = await panelSize(page, "channels");
  expect(wider.width - before.width).toBeGreaterThan(70);
  expect(wider.width - before.width).toBeLessThan(110);

  const timeline = await panelSize(page, "timeline");
  await drag(page, "Resize timeline and mixer area", 0, -60);
  expect(timeline.height - (await panelSize(page, "timeline")).height).toBeGreaterThan(40);

  await page.getByRole("separator", { name: "Resize channels and editor" }).focus();
  await page.keyboard.press("ArrowRight");
  await expect
    .poll(async () => (await panelSize(page, "channels")).width)
    .toBeGreaterThan(wider.width);
  // The step is animated: wait until the panel rests before remembering its size.
  await expect
    .poll(async () => {
      const { width } = await panelSize(page, "channels");
      await page.waitForTimeout(100);
      return (await panelSize(page, "channels")).width - width;
    })
    .toBe(0);
  const kept = await panelSize(page, "channels");

  await page.reload();
  await expect(page.getByRole("separator", { name: "Resize channels and editor" })).toBeAttached();
  await expect
    .poll(async () => Math.abs((await panelSize(page, "channels")).width - kept.width))
    .toBeLessThanOrEqual(2);
});

test("Agent Only keeps the music playing, and Studio comes back as it was", async ({
  page,
  request,
}) => {
  const project = await createProject(request, "Agent Only test", undefined, 20);
  await recordOutput(page);
  await page.goto(`/studio/${project.id}`);
  await drag(page, "Resize channels and editor", 70, 0);
  const channels = await panelSize(page, "channels");
  await page.getByLabel("Message the assistant").fill("my next idea");
  await page.locator(".gt-play").click();
  await page.waitForTimeout(800);

  await startRecording(page);
  await page.getByRole("button", { name: "Agent Only" }).click();
  await expect(page.getByRole("button", { name: "Back to Studio" })).toBeVisible();
  await expect(page.getByLabel("Message the assistant")).toHaveValue("my next idea");
  await page.waitForTimeout(500);
  await page.getByRole("button", { name: "Back to Studio" }).click();
  await expect(page.getByRole("button", { name: "Agent Only" })).toBeVisible();
  await page.waitForTimeout(500);
  const { samples, rate } = await stopRecording(page);

  // Both notes sound in every block, and no sample jumps further than the sines do.
  const level = toneLevel(samples.slice(0, 4096), rate, 440);
  expect(level).toBeGreaterThan(0.1);
  for (let i = 0; i + 4096 <= samples.length; i += 4096) {
    expect(toneLevel(samples.slice(i, i + 4096), rate, 440)).toBeGreaterThan(level * 0.85);
  }
  expect(largestStep(samples)).toBeLessThan(0.06);
  await expect(page.getByLabel("Message the assistant")).toHaveValue("my next idea");
  expect(Math.abs((await panelSize(page, "channels")).width - channels.width)).toBeLessThan(3);
});

test("an export is a readable file with the mix that was set, and originals do not change", async ({
  page,
  request,
}) => {
  const project = await createProject(request, "Export test", undefined, 3);
  const files = () =>
    Promise.all(
      project.tracks.map(async ({ id }) =>
        (await request.get(`/api/projects/${project.id}/tracks/${id}/file`)).body(),
      ),
    );
  const before = await files();
  // Without the bass, and 6 dB lower.
  await request.patch(`/api/projects/${project.id}/tracks/${project.tracks[1]!.id}`, {
    data: { mute: true },
  });
  await request.patch(`/api/projects/${project.id}/tracks/${project.tracks[0]!.id}`, {
    data: { gain_db: -6.0206 },
  });
  await page.goto(`/studio/${project.id}`);
  await page.getByRole("button", { name: "Export", exact: true }).click();
  await expect(page.getByText("Export ready").first()).toBeVisible({ timeout: 30_000 });

  const renders = (await (
    await request.get(`/api/projects/${project.id}/sessions/${project.sessionId}/renders`)
  ).json()) as { id: string; status: string; kind: string; sample_rate: number }[];
  const done = renders.find((render) => render.kind === "export")!;
  expect(done.status).toBe("done");
  const file = await (
    await request.get(`/api/projects/${project.id}/renders/${done.id}/file`)
  ).body();
  expect(file.subarray(0, 4).toString()).toBe("RIFF");

  // Decode it in the browser, which knows nothing about how the file was made.
  const { samples, rate } = await page.evaluate(async (data) => {
    const bytes = Uint8Array.from(atob(data), (c) => c.charCodeAt(0));
    const context = new OfflineAudioContext(2, 1, 48_000);
    const audio = await context.decodeAudioData(bytes.buffer);
    return { samples: [...audio.getChannelData(0).slice(24_000, 48_000)], rate: audio.sampleRate };
  }, file.toString("base64"));
  // 0.4 at the source, -6.02 dB on the fader, and -3.01 dB for a centred mono track.
  expect(toneLevel(samples, rate, 440)).toBeCloseTo(0.4 * 0.5 * Math.SQRT1_2, 2);
  expect(toneLevel(samples, rate, 110)).toBeLessThan(0.001);
  expect(RATE).toBe(44_100);

  const after = await files();
  after.forEach((data, index) => expect(data.equals(before[index]!)).toBe(true));
});

test("an export that finishes before the page first sees it is still announced", async ({
  page,
  request,
}) => {
  const project = await createProject(request, "Fast export", undefined, 1);
  const renders = `/api/projects/${project.id}/sessions/${project.sessionId}/renders`;
  // Hold back the answer that starts the export until the export is done.
  await page.route(`**${renders}`, async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    const response = await route.fetch();
    await expect
      .poll(async () => {
        const [render] = (await (await request.get(renders)).json()) as { status: string }[];
        return render?.status;
      })
      .toBe("done");
    await route.fulfill({ response });
  });
  await page.goto(`/studio/${project.id}`);
  await page.getByRole("button", { name: "Export", exact: true }).click();
  await expect(page.getByText("Export ready")).toHaveCount(1);
});

test("every effect in the menu is saved with the engine's own defaults", async ({
  page,
  request,
}) => {
  const project = await createProject(
    request,
    "Effects test",
    [
      { name: "vocal", hz: 440 },
      { name: "kick", hz: 60 },
    ],
    2,
  );
  const track = `/api/projects/${project.id}/tracks/${project.tracks[0]!.id}`;
  const { effects: types } = (await (await request.get("/api/audio/capabilities")).json()) as {
    effects: string[];
  };
  const filled = await request.patch(track, { data: { effects: types.map((type) => ({ type })) } });
  const defaults = ((await filled.json()) as { effects: { type: string }[] }).effects;
  await request.patch(track, { data: { effects: [] } });

  await page.goto(`/studio/${project.id}`);
  await page.getByRole("tab", { name: "Effects" }).click();
  await page.getByRole("button", { name: "Add effect" }).first().click();
  const items = page.getByRole("menuitem");
  await expect(items).toHaveCount(types.length);
  await page.keyboard.press("Escape");
  for (let i = 0; i < types.length; i++) {
    await page.getByRole("button", { name: "Add effect" }).first().click();
    const saved = page.waitForResponse(
      (response) => response.request().method() === "PATCH" && response.url().endsWith(track),
    );
    await items.nth(i).click();
    expect((await saved).ok()).toBeTruthy();
  }
  // A sidechain is pointed at another track by name.
  const source = page.getByLabel("Listen to");
  await expect(source.getByRole("option")).toHaveText(["Choose a track", "kick"]);

  const { effects } = (await (await request.get(track)).json()) as { effects: { type: string }[] };
  const byType = (list: { type: string }[]) =>
    [...list].sort((a, b) => a.type.localeCompare(b.type));
  expect(byType(effects)).toEqual(byType(defaults));
});

test("a bus groups tracks, takes a send, and lets go of both when removed", async ({
  page,
  request,
}) => {
  const project = await createProject(
    request,
    "Bus test",
    [
      { name: "kick", hz: 60 },
      { name: "snare", hz: 440 },
    ],
    2,
  );
  const session = `/api/projects/${project.id}/sessions/${project.sessionId}`;
  const read = async <T>(path: string) => (await (await request.get(path)).json()) as T;
  type Routed = { output_bus: string | null; sends: { bus: string; level_db: number }[] };

  await page.goto(`/studio/${project.id}`);
  await page.getByRole("button", { name: "Add bus" }).first().click();
  await expect(page.getByRole("group", { name: "Bus 1 bus strip" })).toBeVisible();
  await page.getByRole("tab", { name: "Effects" }).click();
  await page.getByLabel("Output", { exact: true }).selectOption({ label: "Bus 1" });
  const [bus] = await read<{ id: string }[]>(`${session}/buses`);
  await expect
    .poll(async () => (await read<Routed[]>(`${session}/tracks`))[0]!.output_bus)
    .toBe(bus!.id);

  // The other track sends a little of itself to the bus.
  await page
    .getByRole("button", { name: /^snare \(/ })
    .first()
    .click();
  const send = page.getByRole("slider", { name: "Send to Bus 1" });
  await send.focus();
  await send.press("End");
  await expect
    .poll(async () => (await read<Routed[]>(`${session}/tracks`))[1]!.sends)
    .toEqual([{ bus: bus!.id, level_db: 12 }]);
  await expect(page.getByRole("group", { name: "Bus 1 bus strip" })).toContainText("2 tracks");

  await page.getByRole("button", { name: /^Bus 1 bus: No effects/ }).click();
  await page.getByLabel("Bus name").fill("Drums");
  await page.getByLabel("Bus name").press("Enter");
  await expect(page.getByRole("group", { name: "Drums bus strip" })).toBeVisible();
  await page.getByRole("button", { name: "Remove bus" }).click();
  await expect(page.getByRole("group", { name: "Drums bus strip" })).toBeHidden();
  const tracks = await read<Routed[]>(`${session}/tracks`);
  expect(tracks.map(({ output_bus, sends }) => ({ output_bus, sends }))).toEqual([
    { output_bus: null, sends: [] },
    { output_bus: null, sends: [] },
  ]);
});

test("song sections are found, renamed, split, and shown on the timeline", async ({
  page,
  request,
}) => {
  const project = await createProject(request, "Song test", [{ name: "lead", hz: 440 }], 20);
  await page.goto(`/studio/${project.id}`);
  await page.getByRole("tab", { name: "Analysis" }).click();
  await page.getByRole("tab", { name: "Song" }).click();
  await page.getByRole("button", { name: "Find tempo, key, and sections" }).click();
  // One steady tone has no beat, and saying so beats inventing a tempo.
  await expect(page.getByText("No steady beat found")).toBeVisible();

  const name = page.getByLabel("Name of section 1");
  await expect(name).toHaveValue("A");
  await name.fill("Verse");
  await name.press("Enter");
  await expect(page.locator(".ruler-section")).toHaveText(["Verse"]);

  const ruler = (await page.locator(".ruler-lane").boundingBox())!;
  const marker = (await page.locator(".ruler-section").boundingBox())!;
  await page.mouse.click(marker.x + marker.width / 2, ruler.y + ruler.height - 6);
  await page.getByRole("button", { name: "Split at playhead" }).click();
  await expect(page.locator(".ruler-section")).toHaveText(["Verse", "Verse 2"]);
  const start = page.getByLabel("Start of Verse 2 in seconds");
  await start.fill("12");
  await start.press("Enter");

  await page.reload();
  await expect(page.locator(".ruler-section")).toHaveText(["Verse", "Verse 2"]);
  const saved = await request.get(
    `/api/projects/${project.id}/sessions/${project.sessionId}/structure`,
  );
  expect(((await saved.json()) as { sections: unknown }).sections).toEqual([
    { name: "Verse", start_seconds: 0, end_seconds: 12 },
    { name: "Verse 2", start_seconds: 12, end_seconds: 20 },
  ]);
});
