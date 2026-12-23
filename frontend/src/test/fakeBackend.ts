/** An in-memory Mixsmith backend for UI tests: no server, model, or audio is involved. */
import { vi } from "vitest";

import type {
  AssistantRun,
  Conversation,
  MessageInput,
  Preference,
  ProviderId,
  RunEvent,
  RunPreview,
  Separation,
  Track,
} from "../api/types";

const NOW = "2026-01-01T10:00:00Z";
export const SESSION = 7;

function track(id: number, name: string, role: string): Track {
  return {
    id,
    session_id: SESSION,
    position: id,
    name,
    role,
    source_filename: `${name}.wav`,
    stored_filename: `${name}.wav`,
    file_path: `originals/${name}.wav`,
    format: "wav",
    codec: "PCM_24",
    sample_rate: 48000,
    channels: 2,
    frames: 48000 * 60,
    duration_seconds: 60,
    bit_depth: 24,
    file_size: 1000,
    sha256: "0",
    start_offset_seconds: 0,
    gain_db: 0,
    pan: 0,
    mute: false,
    solo: false,
    effects: [],
    output_bus: null,
    sends: [],
    automation: [],
    level_curve: [],
    analyzed: false,
    created_at: NOW,
    updated_at: NOW,
  };
}

export const preview: RunPreview = {
  before_render_id: "render-before",
  after_render_id: "render-after",
  before_revision: 3,
  after_revision: 4,
  start_seconds: 10,
  duration_seconds: 20,
  affected_tracks: [{ id: 1, name: "Lead Vocal" }],
  changes: ["Lead Vocal: gain 0.0 dB to 2.0 dB"],
  before: { integrated_lufs: -18.2, true_peak_dbtp: -4 },
  after: { integrated_lufs: -17.6, true_peak_dbtp: -3.1 },
  checks: [{ name: "true_peak", passed: true, message: "True peak is under the ceiling" }],
  passed: true,
  problem: null,
};

function separation(): Separation {
  return {
    id: "s1",
    session_id: SESSION,
    track_id: 1,
    track_name: "Lead Vocal",
    status: "running",
    progress: null,
    model: "Test model",
    error: null,
    vocals_track_id: null,
    instrumental_track_id: null,
    created_at: NOW,
    started_at: NOW,
    finished_at: null,
  };
}

let projects = 0;

export class FakeBackend {
  /** New for every test: the app keeps chat state per project for as long as the page lives. */
  readonly projectId = `p${++projects}`;
  conversations: Conversation[] = [];
  preferences: Preference[] = [];
  consent = true;
  sent: MessageInput[] = [];
  calls: string[] = [];
  separationInstalled = true;
  separationDownloading = false;
  separations: Separation[] = [];
  created: { provider?: ProviderId; model?: string }[] = [];
  /** Answers the next message with this error instead of starting a run. */
  refuse: { status: number; detail: string } | null = null;
  private events: RunEvent[] = [];
  private readers = new Set<ReadableStreamDefaultController<Uint8Array>>();

  install() {
    vi.stubGlobal("fetch", (input: RequestInfo | URL, init?: RequestInit) =>
      Promise.resolve(this.handle(String(input), init)),
    );
    return this;
  }

  conversation(provider: ProviderId = "ollama", extra: Partial<Conversation> = {}) {
    const made: Conversation = {
      id: `c${this.conversations.length + 1}`,
      project_id: this.projectId,
      provider,
      model: null,
      title: "New conversation",
      message_count: 0,
      running: false,
      created_at: NOW,
      updated_at: NOW,
      summary: null,
      messages: [],
      runs: [],
      active_run_id: null,
      ...extra,
    };
    this.conversations.unshift(made);
    return made;
  }

  /** Send one event of the active run to everyone who follows it. */
  emit<T extends RunEvent["type"]>(type: T, data: Extract<RunEvent, { type: T }>["data"]) {
    const event = {
      run_id: "r1",
      seq: this.events.length + 1,
      type,
      data,
      created_at: NOW,
    } as RunEvent;
    this.events.push(event);
    for (const reader of this.readers) reader.enqueue(this.encode(event));
  }

  /** Cut the event streams, as a lost connection does. */
  drop() {
    for (const reader of this.readers) reader.close();
    this.readers.clear();
  }

  /** Save the reply and end the run. */
  finish(
    text: string,
    status: "completed" | "cancelled" | "failed" = "completed",
    run: Partial<AssistantRun> = {},
  ) {
    const conversation = this.conversations.find((c) => c.active_run_id)!;
    const reply = conversation.messages.find((m) => m.role === "assistant" && m.run_id === "r1")!;
    const error = { code: "timeout", message: "The model took too long", retryable: true } as const;
    Object.assign(reply, {
      content: text,
      status,
      error: status === "failed" ? error : null,
      input_tokens: run.input_tokens ?? null,
      output_tokens: run.output_tokens ?? null,
    });
    Object.assign(conversation.runs[0]!, { active: false, state: status, ...run });
    if (!run.changes) conversation.runs = [];
    Object.assign(conversation, { active_run_id: null, running: false });
    const changes = run.changes?.length ?? 0;
    if (status === "failed") this.emit("run.failed", { state: status, changes, error });
    else this.emit(`run.${status}`, { state: status, changes });
    this.drop();
  }

  private encode(event: RunEvent) {
    return new TextEncoder().encode(
      `id: ${event.seq}\nevent: ${event.type}\ndata: ${JSON.stringify(event)}\n\n`,
    );
  }

  private stream(after: number): Response {
    let mine: ReadableStreamDefaultController<Uint8Array>;
    const body = new ReadableStream<Uint8Array>({
      start: (controller) => {
        mine = controller;
        for (const event of this.events) {
          if (event.seq > after) controller.enqueue(this.encode(event));
        }
        this.readers.add(controller);
      },
      cancel: () => void this.readers.delete(mine),
    });
    return new Response(body, { headers: { "Content-Type": "text/event-stream" } });
  }

  private startRun(conversation: Conversation, input: MessageInput) {
    this.events = [];
    const base = {
      created_at: NOW,
      run_id: "r1",
      status: null,
      selected_track_ids: input.selected_track_ids,
      tool_calls: [],
      notices: [],
      error: null,
      input_tokens: null,
      output_tokens: null,
    };
    // An earlier reply keeps its own run id.
    for (const old of conversation.messages) if (old.run_id === "r1") old.run_id = "r0";
    const question = { ...base, id: `m${this.sent.length}`, role: "user" as const };
    const message = { ...question, content: input.content };
    const reply = { ...base, id: `a${this.sent.length}`, role: "assistant" as const, content: "" };
    const run: AssistantRun = {
      id: "r1",
      conversation_id: conversation.id,
      project_id: this.projectId,
      session_id: SESSION,
      provider: conversation.provider,
      model: null,
      state: "preparing_context",
      active: true,
      intents: [],
      skills: [],
      selected_track_ids: input.selected_track_ids,
      base_revision: 3,
      output_revision: null,
      changes: [],
      preview: null,
      decision: null,
      can_undo: false,
      error: null,
      iterations: 0,
      tool_calls: 0,
      input_tokens: null,
      output_tokens: null,
      created_at: NOW,
      finished_at: null,
    };
    conversation.messages.push(message, reply);
    Object.assign(conversation, { runs: [run], active_run_id: "r1", running: true });
    return { message, run, duplicate: false };
  }

  private handle(url: string, init?: RequestInit): Response {
    const { pathname, searchParams } = new URL(url, "http://localhost");
    const method = init?.method ?? "GET";
    const body = typeof init?.body === "string" ? (JSON.parse(init.body) as never) : undefined;
    const json = (value: unknown, status = 200) => Response.json(value, { status });
    this.calls.push(`${method} ${pathname}`);
    const session = `/api/projects/${this.projectId}/sessions/${SESSION}`;
    const chats = `/api/projects/${this.projectId}/assistant/conversations`;

    switch (pathname) {
      case `/api/projects/${this.projectId}`:
        return json(this.project());
      case `${session}/tracks`:
        return json([track(1, "Lead Vocal", "vocals"), track(2, "Bass", "bass")]);
      case `${session}/buses`:
        return json([]);
      case `${session}/master`:
        return json({ gain_db: 0, effects: [] });
      case `${session}/renders`:
        return json([]);
      case `${session}/separations`:
        return json(this.separations);
      case `/api/projects/${this.projectId}/tracks/1/separations`:
        this.separations = [separation()];
        return json(this.separations[0], 202);
      case `/api/projects/${this.projectId}/separations/s1/cancel`:
        this.separations = [{ ...this.separations[0]!, status: "cancelled" }];
        return json(this.separations[0]);
      case "/api/audio/separation":
        return json({
          available: this.separationInstalled,
          problem: this.separationInstalled
            ? null
            : this.separationDownloading
              ? "The vocal separation model is still being downloaded"
              : "Vocal separation is not installed",
          downloading: this.separationDownloading,
          setup_command: "python3 scripts/setup_vocals.py",
          model: "Test model",
          model_license: "MIT",
          model_source: "https://example.com",
          download_bytes: 913_000_000,
          max_seconds: 1200,
        });
      case "/api/assistant":
        return json(this.overview());
      case `/api/projects/${this.projectId}/assistant/preferences`:
        return json(this.preferences);
      case chats: {
        if (method === "GET") return json(this.conversations);
        this.created.push(body ?? {});
        return json(this.conversation((body as unknown as { provider: ProviderId }).provider), 201);
      }
    }
    if (pathname.endsWith("/models")) {
      const model = { name: "llama3.2:3b", display_name: null, supports_tools: true };
      return json({ provider: "ollama", supported: true, models: [model], message: null });
    }
    if (pathname.endsWith("/confirm") || pathname.includes("/preferences/")) {
      this.preferences = [];
      return json({});
    }
    if (pathname.endsWith("/playback") || pathname.endsWith("/file")) return new Response("audio");
    if (!pathname.startsWith(`${chats}/`)) return json({ detail: "Not in this test" }, 404);

    const [id, ...rest] = pathname.slice(chats.length + 1).split("/");
    const conversation = this.conversations.find((c) => c.id === id);
    if (!conversation) return json({ detail: "Conversation not found" }, 404);
    if (method === "PATCH") Object.assign(conversation, body);
    if (rest.length === 0) return json(conversation);
    if (rest[0] === "messages") {
      if (this.refuse) {
        const { status, detail } = this.refuse;
        this.refuse = null;
        return json({ detail }, status);
      }
      this.sent.push(body!);
      return json(this.startRun(conversation, body!), 202);
    }
    if (rest[0] === "cancel") return json({ cancelled: true });
    if (rest[2] === "events") return this.stream(Number(searchParams.get("after") ?? 0));
    const run = conversation.runs[0]!;
    run.decision = rest[2] === "accept" ? "accepted" : "rejected";
    return json(run);
  }

  private project() {
    const session = {
      id: SESSION,
      project_id: this.projectId,
      name: "Main mix",
      notes: null,
      sample_rate: 48000,
      bit_depth: 24,
      tempo_bpm: null,
      revision: 3,
      created_at: NOW,
      updated_at: NOW,
    };
    return {
      id: this.projectId,
      name: "Demo song",
      description: null,
      settings: {
        sample_rate: 48000,
        bit_depth: 24,
        target_lufs: -14,
        true_peak_ceiling_db: -1,
        export_format: "wav",
        ai_provider: "ollama",
        ollama_model: null,
      },
      workspace_path: "/data/p1",
      session_count: 1,
      created_at: NOW,
      updated_at: NOW,
      sessions: [session],
      folders: [],
    };
  }

  private overview() {
    const provider = (id: ProviderId, inference: string) => ({
      info: { id, name: id, inference, summary: "", data_notice: "" },
      availability: { available: true, installed: true, message: null, capabilities: {} },
    });
    return {
      providers: [provider("codex", "cloud"), provider("ollama", "local")],
      config: { codex: { cloud_consent: this.consent, model: null }, ollama: { model: null } },
    };
  }
}
