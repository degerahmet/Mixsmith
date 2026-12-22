import { expect, type Page, test } from "@playwright/test";

import { createProject } from "./helpers";

async function openHistory(page: Page) {
  await page.getByRole("tab", { name: "History" }).click();
  await expect(page.getByRole("list", { name: "Versions, newest first" })).toBeVisible();
}

const row = (page: Page, text: string | RegExp) =>
  page.locator(".vh-row").filter({ hasText: text });

test("edits become versions that can be named, compared, and restored", async ({
  page,
  request,
}) => {
  const project = await createProject(request, "History test");
  const vocal = `/api/projects/${project.id}/tracks/${project.tracks[0]!.id}`;
  await request.patch(vocal, { data: { gain_db: -12 } });
  await request.patch(vocal, { data: { pan: 0.5 } });

  await page.goto(`/studio/${project.id}`);
  await openHistory(page);
  const rows = page.locator(".vh-row");
  const before = await rows.count();
  expect(before).toBeGreaterThanOrEqual(4);
  await expect(rows.first()).toContainText("Current");

  // Name the version before the pan.
  const target = rows.nth(1);
  await target.getByRole("button", { name: /^Actions for/ }).click();
  await page.getByRole("menuitem", { name: "Rename" }).click();
  await page.getByRole("textbox", { name: /^Name of version/ }).fill("Quiet vocal");
  await page.keyboard.press("Enter");
  const named = row(page, "Quiet vocal");
  await expect(named).toBeVisible();

  // Compare it with the current version, and listen to both.
  await named.getByRole("button", { name: "Compare Quiet vocal as A" }).click();
  await rows
    .first()
    .getByRole("button", { name: / as B$/ })
    .click();
  const compare = page.getByRole("region", { name: "Compare versions" });
  await expect(compare.locator(".vh-changes")).toContainText(/pan/i);
  await compare.getByRole("button", { name: "Render A to listen" }).click();
  await compare.getByRole("button", { name: "Render B to listen" }).click();
  const sideB = compare.getByRole("button", { name: /^B · / });
  await expect(compare.getByRole("button", { name: /^A · / })).toBeVisible();
  await expect(sideB).toBeVisible();
  await sideB.click();
  await expect(sideB).toHaveAttribute("aria-pressed", "true");
  await expect(compare.getByRole("rowheader", { name: "Integrated loudness" })).toBeVisible();

  // Restore: a new version, and nothing is lost.
  await named.getByRole("button", { name: /^Actions for/ }).click();
  await page.getByRole("menuitem", { name: "Restore this version" }).click();
  await expect(rows).toHaveCount(before + 1);
  const track = (await (
    await request.get(`/api/projects/${project.id}/sessions/${project.sessionId}/tracks`)
  ).json()) as { gain_db: number; pan: number }[];
  expect(track[0]).toMatchObject({ gain_db: -12, pan: 0 });
  await expect(rows.first()).toContainText("continues version");
});

test("feedback is kept, and wishes become a preference only after a yes", async ({
  page,
  request,
}) => {
  const project = await createProject(request, "Feedback test");
  await request.patch(`/api/projects/${project.id}/tracks/${project.tracks[0]!.id}`, {
    data: { gain_db: -3 },
  });
  await page.goto(`/studio/${project.id}`);
  await openHistory(page);

  for (const index of [0, 1]) {
    const item = page.locator(".vh-row").nth(index);
    await item.locator(".vh-name").click();
    await item.getByRole("button", { name: "I don't like how this sounds" }).click();
    const reverb = item.getByRole("button", { name: /^Reverb/ });
    await reverb.click();
    await reverb.click();
    await expect(reverb).toHaveAccessibleName("Reverb: less");
    await item.getByRole("button", { name: "Save" }).click();
    await expect(item.getByRole("button", { name: "Edit details" })).toBeVisible();
  }

  await page.reload();
  await openHistory(page);
  await page.locator(".vh-name").first().click();
  await expect(page.getByRole("button", { name: "I don't like how this sounds" })).toHaveAttribute(
    "aria-pressed",
    "true",
  );

  await page.goto("/settings");
  const profile = page.getByRole("region", { name: "Personal sound profile" });
  await expect(profile.locator(".profile-list")).toHaveCount(0);
  const suggestion = profile.locator(".profile-suggestion").filter({ hasText: "Reverb" });
  await suggestion.first().getByRole("button", { name: "Add" }).click();
  await expect(profile.locator(".profile-list")).toContainText("Reverb");
  await profile.getByRole("button", { name: "Reset profile" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Reset" }).click();
  await expect(profile.locator(".profile-list")).toHaveCount(0);
});
