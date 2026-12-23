/** Vocal separation in the real studio page, against a fake backend. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it } from "vitest";

import type { Separation } from "../../api/types";
import { categoryFor } from "../../design/trackColors";
import { FakeBackend } from "../../test/fakeBackend";
import { renderStudio } from "../../test/renderApp";

let backend: FakeBackend;
beforeEach(() => {
  backend = new FakeBackend().install();
});

const started = () =>
  backend.calls.filter((call) => /^POST .*\/tracks\/1\/separations$/.test(call));
const update = (changes: Partial<Separation>) => {
  backend.separations = [{ ...backend.separations[0]!, ...changes }];
};
// Jobs are polled once a second.
const POLL = { timeout: 3000 };

async function openDialog() {
  const user = userEvent.setup();
  renderStudio(backend.projectId);
  await user.click(await screen.findByRole("button", { name: "Separate vocals of Lead Vocal" }));
  return { user, dialog: within(await screen.findByRole("dialog", { name: "Separate vocals" })) };
}

it("says how to install it, and starts nothing", async () => {
  backend.separationInstalled = false;
  const { dialog } = await openDialog();
  expect(await dialog.findByText(/Vocal separation is not installed/)).toHaveTextContent("913 MB");
  expect(dialog.getByText("python3 scripts/setup_vocals.py")).toBeVisible();
  expect(dialog.queryByRole("button", { name: "Separate" })).toBeNull();
  expect(started()).toHaveLength(0);
});

it("waits for a model that is still being downloaded", async () => {
  backend.separationInstalled = false;
  backend.separationDownloading = true;
  const { dialog } = await openDialog();
  expect(await dialog.findByText(/still being downloaded/)).toBeVisible();
  expect(dialog.queryByText(/setup_vocals/)).toBeNull();

  backend.separationInstalled = true;
  backend.separationDownloading = false;
  expect(await dialog.findByRole("button", { name: "Separate" }, { timeout: 5000 })).toBeVisible();
});

it("follows a job from the dialog to the new tracks", async () => {
  const { user, dialog } = await openDialog();
  await user.click(await dialog.findByRole("button", { name: "Separate" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(started()).toHaveLength(1);

  // No made-up percentage while the model loads.
  const bar = await screen.findByRole("progressbar", { name: "Separating Lead Vocal" });
  expect(bar).not.toHaveAttribute("aria-valuenow");
  update({ progress: 0.5 });
  await waitFor(() => expect(bar).toHaveAttribute("aria-valuenow", "50"), POLL);
  update({ status: "done", progress: 1, vocals_track_id: 3, instrumental_track_id: 4 });
  expect(await screen.findByText("Vocals separated", {}, POLL)).toBeVisible();
  expect(screen.queryByRole("progressbar", { name: "Separating Lead Vocal" })).toBeNull();
});

it("shows why a job failed", async () => {
  const { user, dialog } = await openDialog();
  await user.click(await dialog.findByRole("button", { name: "Separate" }));
  await screen.findByRole("progressbar", { name: "Separating Lead Vocal" });
  update({ status: "failed", error: "There was not enough memory" });
  expect(await screen.findByText(/There was not enough memory/, {}, POLL)).toBeVisible();
  // Still there when trying again, after the toast has gone.
  await user.click(screen.getByRole("button", { name: "Separate vocals of Lead Vocal" }));
  expect(await screen.findByText("Last time: There was not enough memory")).toBeVisible();
});

it("can be stopped", async () => {
  const { user, dialog } = await openDialog();
  await user.click(await dialog.findByRole("button", { name: "Separate" }));
  await user.click(await screen.findByRole("button", { name: "Stop" }));
  await waitFor(() =>
    expect(screen.queryByRole("progressbar", { name: "Separating Lead Vocal" })).toBeNull(),
  );
});

it("does not treat the instrumental as a vocal because of its name", () => {
  expect(categoryFor({ name: "Instrumental (Lead Vocal)", role: "instrumental" })).toBe("other");
  expect(categoryFor({ name: "Vocals (Lead Vocal)", role: "vocals" })).toBe("vocals");
});
