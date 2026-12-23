/** The assistant in the real studio page, against a fake backend. */
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { FakeBackend, preview } from "../../test/fakeBackend";
import { renderStudio } from "../../test/renderApp";
import { audio } from "../../test/setup";

let backend: FakeBackend;
beforeEach(() => {
  backend = new FakeBackend().install();
});

/** The retry button of the last reply (other panels have their own "Try again"). */
const retry = async () =>
  within(await screen.findByRole("list", { name: "Conversation" })).findByRole("button", {
    name: "Try again",
  });
const composer = () => screen.findByRole("combobox", { name: "Message the assistant" });
const emit: FakeBackend["emit"] = (type, data) => act(() => backend.emit(type, data));

async function ask(text: string) {
  const user = userEvent.setup();
  const view = renderStudio(backend.projectId);
  await user.type(await composer(), `${text}{Enter}`);
  await waitFor(() => expect(backend.sent).toHaveLength(1));
  return { user, ...view };
}

const changed = {
  changes: [{ tool: "set_track_gain", track_id: 1, text: "Lead Vocal: gain 0.0 dB to 2.0 dB" }],
  preview,
  output_revision: 4,
  can_undo: true,
};

describe("sending and streaming", () => {
  it("streams a reply, then shows the saved one once", async () => {
    await ask("Warm up the vocal");
    expect(backend.sent[0]).toMatchObject({ content: "Warm up the vocal", session_id: 7 });
    expect(backend.sent[0]!.client_id).toMatch(/^[A-Za-z0-9_-]{8,64}$/);
    emit("message.delta", { text: "I will " });
    emit("message.delta", { text: "measure first." });
    expect(await screen.findByText("I will measure first.")).toBeVisible();
    emit("message.completed", { text: "I will measure first." });
    act(() => backend.finish("I will measure first."));
    await screen.findByRole("button", { name: "Send message" });
    expect(screen.getAllByText("I will measure first.")).toHaveLength(1);
    expect(screen.getAllByText("Warm up the vocal")).toHaveLength(1);
  });

  it("shows the tokens a provider reports, live and saved", async () => {
    await ask("Warm up the vocal");
    expect(screen.queryByText(/tokens/)).toBeNull();
    emit("usage.updated", { input_tokens: 1000, output_tokens: 20 });
    expect(await screen.findByText("1,020 tokens (1,000 in, 20 out)")).toBeVisible();
    act(() => backend.finish("Done.", "completed", { input_tokens: 2100, output_tokens: 50 }));
    expect(await screen.findByText("2,150 tokens (2,100 in, 50 out)")).toBeVisible();
    expect(screen.getByText("Conversation: 2,150 tokens (2,100 in, 50 out)")).toBeVisible();
  });

  it("shows no token count when the provider reports none", async () => {
    await ask("Hello");
    act(() => backend.finish("Hi there."));
    await screen.findByRole("button", { name: "Send message" });
    expect(screen.getByText("Hi there.")).toBeVisible();
    expect(screen.queryByText(/tokens/)).toBeNull();
  });

  it("adds a line with Shift+Enter and does not send", async () => {
    const user = userEvent.setup();
    renderStudio(backend.projectId);
    const box = await composer();
    await user.type(box, "one{Shift>}{Enter}{/Shift}two");
    expect(box).toHaveValue("one\ntwo");
    expect(backend.sent).toHaveLength(0);
  });

  it("keeps following after the connection drops", async () => {
    await ask("Hello");
    emit("message.delta", { text: "Hel" });
    await screen.findByText("Hel");
    act(() => backend.drop());
    emit("message.delta", { text: "lo there" });
    expect(await screen.findByText("Hello there")).toBeVisible();
  });

  it("stops a reply and offers to try again", async () => {
    const { user } = await ask("Hello");
    await user.click(await screen.findByRole("button", { name: "Stop the reply" }));
    await waitFor(() => expect(backend.calls.some((c) => c.endsWith("/cancel"))).toBe(true));
    act(() => backend.finish("", "cancelled"));
    await user.click(await retry());
    await waitFor(() => expect(backend.sent).toHaveLength(2));
    expect(backend.sent[1]!.content).toBe("Hello");
    expect(backend.sent[1]!.client_id).not.toBe(backend.sent[0]!.client_id);
  });

  it("gives the text back when the message is refused", async () => {
    backend.refuse = { status: 409, detail: "The assistant is already working" };
    const user = userEvent.setup();
    renderStudio(backend.projectId);
    await user.type(await composer(), "Hello{Enter}");
    expect(await screen.findByText("The assistant is already working")).toBeVisible();
    expect(await composer()).toHaveValue("Hello");
  });

  it("shows a failed reply's error", async () => {
    await ask("Hello");
    act(() => backend.finish("", "failed"));
    await retry();
    expect(screen.getByText("The model took too long")).toBeVisible();
  });
});

describe("tracks", () => {
  it("mentions a track with @ and sends its id", async () => {
    const user = userEvent.setup();
    renderStudio(backend.projectId);
    const box = await composer();
    // The list needs the session's tracks.
    await screen.findAllByText("Lead Vocal");
    await user.type(box, "Warm up @lea");
    expect(await screen.findByRole("option", { name: /Lead Vocal/ })).toBeVisible();
    await user.keyboard("{Enter}");
    expect(box).toHaveValue("Warm up Lead Vocal ");
    await user.keyboard("{Enter}");
    await waitFor(() => expect(backend.sent[0]?.selected_track_ids).toEqual([1]));
  });

  it("marks a track only while a tool works on it, then shows the finished step", async () => {
    const { container } = await ask("Turn up the vocal");
    emit("tool.started", {
      call_id: "t1",
      name: "set_track_gain",
      arguments: { track_id: 1, gain_db: 2 },
    });
    const card = await screen.findByRole("button", { name: /Set gain to/ });
    expect(card).toHaveAttribute("aria-expanded", "false");
    await waitFor(() =>
      expect(container.querySelectorAll("[data-processing]").length).toBeGreaterThan(0),
    );
    emit("tool.completed", { call_id: "t1", name: "set_track_gain", summary: "Gain is 2 dB" });
    await waitFor(() => expect(container.querySelectorAll("[data-processing]")).toHaveLength(0));
    expect(within(card).getByText("Done")).toBeInTheDocument();
  });
});

describe("changes to review", () => {
  async function review() {
    const view = await ask("Turn up the vocal");
    act(() => backend.finish("Turned it up.", "completed", changed));
    const card = await screen.findByRole("region", { name: "Changes to review" });
    return { ...view, card };
  }

  it("shows measurements without a verdict, and plays both versions", async () => {
    const { user, card, playback } = await review();
    expect(within(card).getByText("-18.2 LUFS")).toBeVisible();
    expect(within(card).getByText("-17.6 LUFS")).toBeVisible();
    expect(card).not.toHaveTextContent(/improved|sounds better/i);

    act(() => playback.engine.seek(15));
    await user.click(within(card).getByRole("button", { name: "After" }));
    // The version changes once its audio is ready, at the same moment of the song.
    await waitFor(() =>
      expect(playback.getState().version).toMatchObject({ renderId: "render-after", offset: 10 }),
    );
    expect(playback.engine.position).toBeCloseTo(15, 1);
    await waitFor(() => expect(playback.engine.getSnapshot().playing).toBe(true));
    await user.click(within(card).getByRole("button", { name: "Before" }));
    await waitFor(() =>
      expect(playback.getState().version).toMatchObject({ renderId: "render-before" }),
    );
    expect(playback.engine.position).toBeCloseTo(15, 1);
    await user.click(within(card).getByRole("button", { name: "Live mix" }));
    await waitFor(() => expect(playback.getState().version).toEqual({ kind: "mix" }));
    expect(playback.engine.position).toBeCloseTo(15, 1);
  });

  it("keeps or undoes the changes", async () => {
    const { user, card } = await review();
    await user.click(within(card).getByRole("button", { name: "Keep" }));
    expect(await screen.findByText("Changes kept")).toBeVisible();
    await user.click(within(card).getByRole("button", { name: "Undo changes" }));
    expect(await screen.findByText("Changes undone")).toBeVisible();
    expect(within(card).queryByRole("button", { name: "Undo changes" })).toBeNull();
  });
});

describe("providers and memory", () => {
  it("starts a new conversation with the chosen provider", async () => {
    const user = userEvent.setup();
    renderStudio(backend.projectId);
    await user.click(await screen.findByRole("button", { name: /Assistant: Ollama. Change/ }));
    await user.click(await screen.findByRole("menuitem", { name: /Codex CLI/ }));
    await user.type(await composer(), "Hello{Enter}");
    await waitFor(() => expect(backend.created).toEqual([{ provider: "codex" }]));
  });

  it("does not offer Codex before cloud use is allowed", async () => {
    backend.consent = false;
    const user = userEvent.setup();
    renderStudio(backend.projectId);
    await user.click(await screen.findByRole("button", { name: /Assistant: Ollama. Change/ }));
    const codex = await screen.findByRole("menuitem", { name: /Codex CLI/ });
    expect(codex).toHaveAttribute("aria-disabled", "true");
  });

  it("renames a conversation", async () => {
    backend.conversation("ollama", { title: "Old name" });
    const user = userEvent.setup();
    renderStudio(backend.projectId);
    await user.click(await screen.findByRole("button", { name: /Conversation: Old name/ }));
    await user.click(await screen.findByRole("menuitem", { name: /Rename/ }));
    const name = await screen.findByLabelText("Name");
    await user.clear(name);
    await user.type(name, "Vocal ideas{Enter}");
    expect(await screen.findByRole("button", { name: /Conversation: Vocal ideas/ })).toBeVisible();
  });

  it("asks before remembering a preference", async () => {
    backend.preferences = [
      {
        id: "pref1",
        text: "I like warm vocals",
        status: "proposed",
        project_id: backend.projectId,
        created_at: "2026-01-01T10:00:00Z",
      },
    ];
    const user = userEvent.setup();
    renderStudio(backend.projectId);
    await user.click(await screen.findByRole("button", { name: "In this project" }));
    await waitFor(() => expect(screen.queryByText(/I like warm vocals/)).toBeNull());
    expect(backend.calls.some((c) => c.endsWith("/preferences/pref1/confirm"))).toBe(true);
  });
});

describe("continuity", () => {
  it("shows the saved conversation and picks up a running reply after a reload", async () => {
    const first = await ask("Hello");
    emit("message.delta", { text: "Working on it" });
    await screen.findByText("Working on it");
    first.unmount();
    // A reload: nothing survives in the page, only what the backend saved.
    vi.resetModules();
    const reloaded = await import("../../test/renderApp");
    reloaded.renderStudio(backend.projectId);
    expect(await screen.findByText("Working on it")).toBeVisible();
    act(() => backend.finish("All done."));
    expect(await screen.findByText("All done.")).toBeVisible();
    expect(backend.sent).toHaveLength(1);
  });

  it("switches to Agent Only and back without touching the run, draft, or playback", async () => {
    const { user, playback, container } = await ask("Hello");
    const panels = () =>
      [...container.querySelectorAll("[data-panel]")].map((panel) => panel.id).sort();
    const layout = panels();
    expect(layout.length).toBeGreaterThan(2);
    emit("message.delta", { text: "Thinking about it" });
    await screen.findByText("Thinking about it");
    await user.type(await composer(), "my next idea");
    await act(() => playback.engine.play());
    audio.time = 12;
    const before = { ...audio };

    await user.click(screen.getByRole("button", { name: "Agent Only" }));
    expect(await screen.findByRole("button", { name: "Back to Studio" })).toBeVisible();
    expect(screen.getByText("Thinking about it")).toBeVisible();
    expect(await composer()).toHaveValue("my next idea");
    emit("message.delta", { text: ", nearly there" });
    expect(await screen.findByText("Thinking about it, nearly there")).toBeVisible();

    await user.click(screen.getByRole("button", { name: "Back to Studio" }));
    await screen.findByRole("button", { name: "Agent Only" });
    expect(screen.getByText("Thinking about it, nearly there")).toBeVisible();
    expect(panels()).toEqual(layout);
    expect(playback.engine.getSnapshot().playing).toBe(true);
    // Sources are scheduled a few milliseconds ahead of the clock.
    expect(playback.engine.position).toBeCloseTo(12, 1);
    expect(audio).toEqual(before);
    expect(backend.sent).toHaveLength(1);
    expect(backend.calls.some((c) => c.endsWith("/cancel"))).toBe(false);
  });
});
