/** The mastering workspace in the real app, against a fake backend. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it } from "vitest";

import { FakeMastering } from "../../test/fakeMastering";
import { renderStudio } from "../../test/renderApp";
import { audio } from "../../test/setup";

function open(fake: FakeMastering) {
  fake.install();
  return { user: userEvent.setup(), ...renderStudio(`${fake.backend.projectId}/master`) };
}
const button = (name: string | RegExp) => screen.findByRole("button", { name });
const last = (fake: FakeMastering) => fake.sent.at(-1);

it("starts a master of the mix with the project's targets", async () => {
  const fake = new FakeMastering(null);
  const { user } = open(fake);
  await user.click(await button("Create a master"));
  await user.click(await button("Create master"));
  await waitFor(() => expect(last(fake)?.call).toBe("POST /mastering"));
  expect(last(fake)!.body).toMatchObject({
    session_id: 7,
    targets: { integrated_lufs: -14, true_peak_dbtp: -1 },
  });
});

it("renders a master and says when it no longer matches the settings", async () => {
  const fake = new FakeMastering();
  const { user } = open(fake);
  await user.click(await button("Render master"));
  expect(await screen.findByText("The master matches the current settings.")).toBeVisible();
  expect(last(fake)?.call).toBe("POST /mastering/m1/candidates");
  fake.item!.candidates[0]!.outdated = true;
  await user.click(screen.getByRole("tab", { name: "Chain" }));
  await user.click(
    (await screen.findAllByRole("switch", { name: /enabled|bypass|high-pass/i }))[0]!,
  );
  expect(await screen.findByText(/The settings changed/)).toBeVisible();
});

it("switches sides at the same position without restarting the audio", async () => {
  const fake = new FakeMastering();
  fake.candidate();
  const { user, playback } = open(fake);
  const heads = within(await screen.findByRole("group", { name: "Listen to" }));
  await user.click(heads.getByRole("button", { name: /Mastered/ }));
  await waitFor(() => expect(playback.engine.activeGroup).toBe("comparison"));
  await user.click(
    within(screen.getByRole("region", { name: "Compare" })).getByRole("button", { name: "Play" }),
  );
  await waitFor(() => expect(playback.engine.getSnapshot().playing).toBe(true));
  // Both sides, and the two tracks of the live mix that waits in the background.
  await waitFor(() => expect(audio.sources).toBe(4));
  audio.time += 12;
  await user.click(heads.getByRole("button", { name: /Original/ }));
  expect(heads.getByRole("button", { name: /Original/ })).toHaveAttribute("aria-pressed", "true");
  expect(playback.engine.position).toBeCloseTo(12, 0);
  expect(audio).toMatchObject({ sources: 4, stops: 0, contexts: 1 });
  expect(playback.getState().version).toMatchObject({ label: "Original" });
});

it("shows a refused change and keeps the workspace", async () => {
  const fake = new FakeMastering();
  const { user } = open(fake);
  fake.refuse = { status: 409, detail: "The settings changed since you read them." };
  const profile = await screen.findByRole("combobox", { name: "Profile" });
  await within(profile).findByRole("option", { name: "Warm" });
  await user.selectOptions(profile, "warm");
  expect(await screen.findByText("The settings changed since you read them.")).toBeVisible();
  expect(last(fake)).toMatchObject({
    call: "POST /mastering/m1/generate",
    body: { profile: "warm", expected_revision: 1 },
  });
  expect(await button("Render master")).toBeEnabled();
});

it("offers reference matching only with a reference", async () => {
  open(new FakeMastering());
  const profile = await screen.findByRole("combobox", { name: "Profile" });
  await within(profile).findByRole("option", { name: "Warm" });
  expect(within(profile).queryByRole("option", { name: "Reference match" })).toBeNull();
});

it("exports the shown master, and asks first when the mix has changed", async () => {
  const fake = new FakeMastering({ stale: "The mix changed after this master was started." });
  fake.candidate();
  const { user } = open(fake);
  await user.click(await screen.findByRole("tab", { name: "Export" }));
  const submit = await button("Export master");
  expect(submit).toBeDisabled();
  await user.selectOptions(screen.getByRole("combobox", { name: "Format" }), "mp3");
  expect(screen.queryByRole("combobox", { name: "Bit depth" })).toBeNull();
  await user.click(screen.getByRole("checkbox", { name: /Export the older version/ }));
  await user.click(submit);
  await waitFor(() => expect(last(fake)?.call).toBe("POST /mastering-candidates/cand1/exports"));
  expect(last(fake)!.body).toEqual({ format: "mp3", accept_stale: true });
});

it("does not export a region preview", async () => {
  const fake = new FakeMastering();
  fake.candidate({ start_seconds: 5, duration_seconds: 15 });
  const { user } = open(fake);
  await user.click(await screen.findByRole("tab", { name: "Export" }));
  expect(await screen.findByText(/Render the full master first/)).toBeVisible();
  expect(screen.queryByRole("button", { name: "Export master" })).toBeNull();
});

it("lists the findings and leaves the verdict to the listener", async () => {
  const fake = new FakeMastering();
  fake.candidate();
  const { user } = open(fake);
  await user.click(await screen.findByRole("tab", { name: "Report" }));
  expect(await screen.findByText("The limiter reduced peaks by up to 5.0 dB.")).toBeVisible();
  expect(screen.getByText(/for your\s+ears to decide/)).toBeVisible();
  expect(screen.getByRole("link", { name: "Download report (JSON)" })).toHaveAttribute(
    "href",
    expect.stringContaining("/mastering-candidates/cand1/report"),
  );
});
