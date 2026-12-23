/**
 * The live state of assistant runs, outside React: a reply keeps streaming (and stays
 * visible) when the assistant panel is resized, collapsed, or swapped between the studio
 * panel and Agent Only. Only the stop button ends a run.
 */
import type { QueryClient } from "@tanstack/react-query";

import { runEventsUrl, sendMessage } from "../api/assistant";
import { ApiError, errorMessage } from "../api/client";
import { followRun } from "../api/runStream";
import type { RunEvent, RunPreview, RunState, TokenUsage, ToolCallRecord } from "../api/types";

/** The reply being worked on right now. */
export interface LiveTurn {
  /** null until the backend accepted the message. */
  runId: string | null;
  prompt: string;
  selectedTrackIds: number[];
  /** Finished messages, then the one being written. */
  messages: string[];
  partial: string;
  state: RunState;
  skills: string[];
  toolCalls: ToolCallRecord[];
  notices: string[];
  preview: RunPreview | null;
  renderSeconds: number | null;
  usage: TokenUsage | null;
  error: string | null;
  status: "streaming" | "completed" | "cancelled" | "failed";
}

export interface ChatEntry {
  live: LiveTurn | null;
  error: string | null;
}

export interface OutgoingMessage {
  content: string;
  sessionId?: number;
  selectedTrackIds: number[];
}

export function newTurn(prompt: string, selectedTrackIds: number[], runId: string | null = null) {
  const turn: LiveTurn = {
    runId,
    prompt,
    selectedTrackIds,
    messages: [],
    partial: "",
    state: "preparing_context",
    skills: [],
    toolCalls: [],
    notices: [],
    preview: null,
    renderSeconds: null,
    usage: null,
    error: null,
    status: "streaming",
  };
  return turn;
}

export function liveText(turn: LiveTurn): string {
  return [...turn.messages, turn.partial].filter(Boolean).join("\n\n");
}

export function applyEvent(turn: LiveTurn, event: RunEvent): LiveTurn {
  switch (event.type) {
    case "state.changed":
      return { ...turn, state: event.data.state, renderSeconds: null };
    case "skill.selected":
      return { ...turn, skills: event.data.skills.map((skill) => skill.title) };
    case "message.delta":
      return { ...turn, partial: turn.partial + event.data.text };
    case "message.completed":
      // The finished message replaces the deltas that built it.
      return { ...turn, messages: [...turn.messages, event.data.text], partial: "" };
    case "tool.started":
      return {
        ...turn,
        toolCalls: [
          ...turn.toolCalls,
          {
            call_id: event.data.call_id,
            name: event.data.name,
            arguments: event.data.arguments,
            ok: null,
            summary: null,
          },
        ],
      };
    case "tool.completed":
    case "tool.failed": {
      const { call_id, summary } = event.data;
      const ok = event.type === "tool.completed";
      return {
        ...turn,
        toolCalls: turn.toolCalls.map((call) =>
          call.call_id === call_id && call.ok === null ? { ...call, ok, summary } : call,
        ),
      };
    }
    case "render.progress":
      return { ...turn, renderSeconds: event.data.elapsed_seconds };
    case "preview.ready":
      return { ...turn, preview: event.data.preview };
    case "notice":
      return { ...turn, notices: [...turn.notices, event.data.message] };
    case "usage.updated":
      return { ...turn, usage: event.data };
    case "run.completed":
      return {
        ...turn,
        status: "completed",
        state: event.data.state,
        usage: event.data.usage ?? turn.usage,
      };
    case "run.cancelled":
      return {
        ...turn,
        status: "cancelled",
        state: event.data.state,
        usage: event.data.usage ?? turn.usage,
      };
    case "run.failed":
      return {
        ...turn,
        status: "failed",
        state: event.data.state,
        usage: event.data.usage ?? turn.usage,
        error: event.data.error.message,
      };
    default:
      return turn;
  }
}

const IDLE: ChatEntry = { live: null, error: null };
const chats = new Map<string, ChatEntry>();
const listeners = new Set<() => void>();
/** Messages whose request failed without an answer: the backend may have them already. */
const unanswered = new Map<string, { content: string; clientId: string }>();

export const chatKey = (projectId: string, conversationId: string) =>
  `${projectId}:${conversationId}`;

// Conversations live under ["projects"], so project mutations refresh them too.
export const conversationsKey = (projectId: string) =>
  ["projects", "detail", projectId, "assistant"] as const;

export function subscribeChats(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function getChat(key: string | null): ChatEntry {
  return (key && chats.get(key)) || IDLE;
}

export function setChat(key: string, update: (entry: ChatEntry) => ChatEntry) {
  chats.set(key, update(chats.get(key) ?? IDLE));
  for (const listener of listeners) listener();
}

/** Tools that only read; anything else may have changed what the studio shows. */
const READS = /^(get_|list_|analyze_|detect_|compare_)/;

async function follow(
  queryClient: QueryClient,
  projectId: string,
  conversationId: string,
  runId: string,
) {
  const key = chatKey(projectId, conversationId);
  const refreshStudio = () => void queryClient.invalidateQueries({ queryKey: ["projects"] });
  try {
    await followRun(runEventsUrl(projectId, conversationId, runId), (event) => {
      setChat(key, (entry) => ({
        ...entry,
        live: entry.live ? applyEvent(entry.live, event) : entry.live,
      }));
      if (event.type === "tool.completed" && !READS.test(event.data.name)) refreshStudio();
      else if (event.type === "render.completed") refreshStudio();
      else if (event.type === "preference.proposed") refreshStudio();
    });
  } catch (error) {
    setChat(key, (entry) => ({ ...entry, error: errorMessage(error) }));
  } finally {
    // Show the saved reply before the live one goes away, so nothing flickers.
    await queryClient.invalidateQueries({ queryKey: ["projects"] });
    setChat(key, (entry) => ({ ...entry, live: null }));
  }
}

/** Send a message. False when no run started, so the caller can give the text back. */
export async function sendTurn(
  queryClient: QueryClient,
  projectId: string,
  conversationId: string,
  message: OutgoingMessage,
): Promise<boolean> {
  const key = chatKey(projectId, conversationId);
  if (getChat(key).live) return false;
  setChat(key, () => ({
    error: null,
    live: newTurn(message.content, message.selectedTrackIds),
  }));
  const earlier = unanswered.get(key);
  const clientId =
    earlier?.content === message.content ? earlier.clientId : crypto.randomUUID().replace(/-/g, "");
  let runId: string;
  try {
    const accepted = await sendMessage(projectId, conversationId, {
      content: message.content,
      client_id: clientId,
      ...(message.sessionId === undefined ? {} : { session_id: message.sessionId }),
      selected_track_ids: message.selectedTrackIds,
    });
    runId = accepted.run.id;
    unanswered.delete(key);
  } catch (error) {
    if (error instanceof ApiError && error.status !== 0) unanswered.delete(key);
    else unanswered.set(key, { content: message.content, clientId });
    setChat(key, () => ({ live: null, error: errorMessage(error) }));
    return false;
  }
  setChat(key, (entry) => ({ ...entry, live: entry.live && { ...entry.live, runId } }));
  await follow(queryClient, projectId, conversationId, runId);
  return true;
}

/** Pick up a run that is already going, for example after a reload. */
export function attachRun(
  queryClient: QueryClient,
  projectId: string,
  conversationId: string,
  run: { id: string; prompt: string; selectedTrackIds: number[] },
) {
  const key = chatKey(projectId, conversationId);
  if (getChat(key).live) return;
  setChat(key, () => ({ error: null, live: newTurn(run.prompt, run.selectedTrackIds, run.id) }));
  void follow(queryClient, projectId, conversationId, run.id);
}
