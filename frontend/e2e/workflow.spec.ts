/** The whole way of a musician through Mixsmith, in one browser session. */
import { expect, type Page, test } from "@playwright/test";

import { createProject, sineWav } from "./helpers";

const wav = (name: string, hz: number) => ({
  name: `${name}.wav`,
  mimeType: "audio/wav",
  buffer: sineWav(hz, 4),
});

interface TrackState {
  id: number;
  name: string;
  gain_db: number;
}

async function sessionOf(page: Page) {
  const projectId = /\/studio\/([^/?]+)/.exec(page.url())![1]!;
  const { sessions } = (await (await page.request.get(`/api/projects/${projectId}`)).json()) as {
    sessions: { id: number }[];
  };
  const base = `/api/projects/${projectId}`;
  const tracks = async () =>
    (await (
      await page.request.get(`${base}/sessions/${sessions[0]!.id}/tracks`)
    ).json()) as TrackState[];
  const originals = async () =>
    Promise.all(
      (await tracks()).map(async ({ id }) => {
        const response = await page.request.get(`${base}/tracks/${id}/file`);
        expect(response.ok()).toBe(true);
        return (await response.body()).toString("base64");
      }),
    );
  return { base, sessionId: sessions[0]!.id, tracks, originals };
}

const openHistory = (page: Page) => page.getByRole("tab", { name: "History" }).click();

test("import, change, preview twice, compare, rate, restore, reload, and export", async ({
  page,
}) => {
  await page.goto("/projects");
  await page.getByRole("button", { name: "Import project" }).click();
  await page.getByRole("button", { name: "Multitrack stems" }).click();
  await page.getByLabel("Files to import").setInputFiles([wav("vocal", 440), wav("bass", 110)]);
  await page.getByRole("button", { name: "Check the files" }).click();
  await page.getByLabel("Project name").fill("Whole way");
  await page.getByRole("button", { name: "Create project" }).click();
  await page.getByRole("button", { name: "Open in studio" }).click();
  await expect(page).toHaveURL(/\/studio\//);
  const session = await sessionOf(page);
  const before = await session.originals();
  expect(before).toHaveLength(2);

  // A fader moved with the keyboard is one version, not one for each key press.
  await openHistory(page);
  const rows = page.locator(".vh-row");
  await expect(rows).toHaveCount(1);
  const fader = page.getByRole("slider", { name: "vocal gain" }).first();
  await fader.focus();
  for (let i = 0; i < 4; i++) await page.keyboard.press("ArrowDown");
  await expect(rows).toHaveCount(2);
  const quieter = (await session.tracks()).find(({ name }) => name === "vocal")!.gain_db;
  expect(quieter).toBeLessThan(0);

  // Render and compare both versions.
  await rows
    .nth(1)
    .getByRole("button", { name: / as A$/ })
    .click();
  await rows
    .nth(0)
    .getByRole("button", { name: / as B$/ })
    .click();
  const compare = page.getByRole("region", { name: "Compare versions" });
  await compare.getByRole("button", { name: "Render A to listen" }).click();
  await compare.getByRole("button", { name: "Render B to listen" }).click();
  const [a, b] = ["A", "B"].map((side) =>
    compare.getByRole("button", { name: new RegExp(`^${side} · `) }),
  );
  await a!.click();
  await expect(a!).toHaveAttribute("aria-pressed", "true");
  await b!.click();
  await expect(b!).toHaveAttribute("aria-pressed", "true");

  await rows.nth(0).locator(".vh-name").click();
  await rows.nth(0).getByRole("button", { name: "I don't like how this sounds" }).click();

  await rows
    .nth(1)
    .getByRole("button", { name: /^Actions for/ })
    .click();
  await page.getByRole("menuitem", { name: "Restore this version" }).click();
  await expect(rows).toHaveCount(3);

  await page.reload();
  await openHistory(page);
  await expect(rows).toHaveCount(3);
  await expect(rows.first()).toContainText("Current");
  expect((await session.tracks()).map(({ gain_db }) => gain_db)).toEqual([0, 0]);
  const feedback = (await (await page.request.get(`${session.base}/feedback`)).json()) as {
    rating: string;
  }[];
  expect(feedback).toMatchObject([{ rating: "dislike" }]);

  await page.getByRole("button", { name: "Export", exact: true }).click();
  const download = page.getByRole("link", { name: "Download WAV" });
  await expect(download).toBeVisible({ timeout: 30_000 });
  const file = await (await page.request.get((await download.getAttribute("href"))!)).body();
  expect(file.toString("latin1", 0, 4)).toBe("RIFF");
  expect(await session.originals()).toEqual(before);
});

test("the assistant changes one thing, and the user listens, undoes, and keeps", async ({
  page,
  request,
}) => {
  const project = await createProject(request, "Assistant test", undefined, 4);
  const vocal = project.tracks[0]!.id;
  await request.patch(`/api/projects/${project.id}/settings`, {
    data: { ai_provider: "ollama", ollama_model: "qwen3:4b" },
  });
  await page.goto(`/studio/${project.id}`);
  const session = await sessionOf(page);
  const gain = async () => (await session.tracks()).find(({ id }) => id === vocal)!.gain_db;
  const ask = async (text: string) => {
    await page.getByLabel("Message the assistant").fill(text);
    await page.getByRole("button", { name: "Send message" }).click();
  };

  await ask(`Turn down track ${vocal} (vocal) by 3 dB`);
  const review = page.getByRole("region", { name: "Changes to review" });
  await expect(review.getByRole("button", { name: "Keep" })).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText("Please listen to both versions")).toBeVisible();
  // Two model answers of 1000 and 20 tokens each, as the server reported them.
  const tokens = "2,040 tokens (2,000 in, 40 out)";
  await expect(page.getByText(tokens, { exact: true })).toBeVisible();
  await expect(page.getByText(`Conversation: ${tokens}`)).toBeVisible();
  expect(await gain()).toBe(-3);

  const listen = review.getByRole("group", { name: "Listen before and after" });
  for (const side of ["Before", "After"]) {
    await listen.getByRole("button", { name: side }).click();
    await expect(listen.getByRole("button", { name: side })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  }
  await review.getByRole("button", { name: "Undo changes" }).click();
  await expect(review.getByText("Changes undone")).toBeVisible();
  await expect.poll(gain).toBe(0);

  await ask(`Turn down track ${vocal} (vocal) by 2 dB`);
  await expect(review).toHaveCount(2);
  await review.last().getByRole("button", { name: "Keep" }).click();
  await expect(review.last().getByText("Changes kept")).toBeVisible();
  await expect.poll(gain).toBe(-2);

  // The conversation is stored, and the history says who made the change.
  await page.reload();
  await expect(page.getByText("Changes kept")).toBeVisible();
  await openHistory(page);
  await expect(page.locator(".vh-row").first()).toContainText(/assistant/i);
});
