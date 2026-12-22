import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useSyncExternalStore } from "react";

import {
  cancelTurn,
  createConversation,
  deleteConversation,
  getAssistantOverview,
  getConversation,
  listConversations,
  listModels,
  sendMessage,
  updateAssistantConfig,
} from "../api/assistant";
import { errorMessage } from "../api/client";
import type { AgentEvent, ConversationInput, ProviderId, ToolCallRecord } from "../api/types";

const assistantKey = ["assistant"] as const;
// Conversations live under ["projects"], so project mutations refresh them too.
const conversationsKey = (projectId: string) =>
  ["projects", "detail", projectId, "assistant"] as const;

export function useAssistantOverview() {
  return useQuery({
    queryKey: [...assistantKey, "overview"],
    queryFn: ({ signal }) => getAssistantOverview(false, signal),
  });
}

export function useRefreshAssistant() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => getAssistantOverview(true),
    onSuccess: (data) => queryClient.setQueryData([...assistantKey, "overview"], data),
  });
}

export function useProviderModels(provider: ProviderId, enabled = true) {
  return useQuery({
    queryKey: [...assistantKey, "models", provider],
    queryFn: ({ signal }) => listModels(provider, signal),
    enabled,
    retry: false,
  });
}

export function useUpdateAssistantConfig() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: updateAssistantConfig,
    onSuccess: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: assistantKey }),
        queryClient.invalidateQueries({ queryKey: ["projects"] }),
      ]),
  });
}

export function useConversations(projectId: string) {
  return useQuery({
    queryKey: [...conversationsKey(projectId), "list"],
    queryFn: ({ signal }) => listConversations(projectId, signal),
  });
}

export function useConversation(projectId: string, id: string | null) {
  return useQuery({
    queryKey: [...conversationsKey(projectId), "conversation", id],
    queryFn: ({ signal }) => getConversation(projectId, id ?? "", signal),
    enabled: id !== null,
  });
}

export function useCreateConversation(projectId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: ConversationInput = {}) => createConversation(projectId, input),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["projects"] }),
  });
}

export function useDeleteConversation(projectId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => deleteConversation(projectId, id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["projects"] }),
  });
}

/** The reply being streamed right now. */
export interface LiveTurn {
  prompt: string;
  text: string;
  toolCalls: ToolCallRecord[];
  notices: string[];
  error: string | null;
  status: "streaming" | "completed" | "cancelled" | "failed";
}

function applyEvent(turn: LiveTurn, event: AgentEvent): LiveTurn {
  switch (event.type) {
    case "text_delta":
      return { ...turn, text: turn.text + event.text };
    case "message":
      // The finished message replaces the deltas that built it.
      return { ...turn, text: event.text };
    case "tool_call_started":
      return {
        ...turn,
        toolCalls: [
          ...turn.toolCalls,
          {
            call_id: event.call_id,
            name: event.name,
            arguments: event.arguments,
            ok: null,
            summary: null,
          },
        ],
      };
    case "tool_call_finished":
      return {
        ...turn,
        toolCalls: turn.toolCalls.map((call) =>
          call.call_id === event.call_id ? { ...call, ok: event.ok, summary: event.summary } : call,
        ),
      };
    case "notice":
      return { ...turn, notices: [...turn.notices, event.message] };
    case "error":
      return { ...turn, error: event.message };
    case "done":
      return { ...turn, status: event.status };
    default:
      return turn;
  }
}

/*
 * Streaming state lives in a module-level store, not in component state, so a reply keeps
 * streaming (and stays visible) when the assistant panel is resized, collapsed, or swapped
 * between the studio panel and Agent Only. Only the stop button cancels a reply.
 */

interface ChatEntry {
  live: LiveTurn | null;
  error: string | null;
  running: boolean;
}

const IDLE: ChatEntry = { live: null, error: null, running: false };
const chats = new Map<string, ChatEntry>();
const chatListeners = new Set<() => void>();

const chatKey = (projectId: string, conversationId: string) => `${projectId}:${conversationId}`;

function setChat(key: string, update: (entry: ChatEntry) => ChatEntry) {
  chats.set(key, update(chats.get(key) ?? IDLE));
  for (const listener of chatListeners) listener();
}

function subscribeChats(listener: () => void) {
  chatListeners.add(listener);
  return () => chatListeners.delete(listener);
}

/**
 * Send messages to one conversation and follow the streamed reply. When the turn ends
 * the saved conversation is refetched, so the live turn is only shown while it runs.
 */
export function useAssistantChat(projectId: string, conversationId: string | null) {
  const queryClient = useQueryClient();
  const key = conversationId ? chatKey(projectId, conversationId) : null;
  const entry = useSyncExternalStore(subscribeChats, () => (key ? (chats.get(key) ?? IDLE) : IDLE));

  const send = useCallback(
    // `id` overrides the conversation when it was created a moment ago.
    async (prompt: string, id: string | null = conversationId) => {
      if (!id) return false;
      const target = chatKey(projectId, id);
      if (chats.get(target)?.running) return false;
      let started = false;
      setChat(target, () => ({
        running: true,
        error: null,
        live: { prompt, text: "", toolCalls: [], notices: [], error: null, status: "streaming" },
      }));
      try {
        await sendMessage(projectId, id, prompt, (event) => {
          started = true;
          setChat(target, (current) => ({
            ...current,
            live: current.live ? applyEvent(current.live, event) : current.live,
          }));
        });
      } catch (caught) {
        setChat(target, (current) => ({ ...current, error: errorMessage(caught) }));
      } finally {
        await queryClient.invalidateQueries({ queryKey: conversationsKey(projectId) });
        setChat(target, (current) => ({ ...current, running: false, live: null }));
      }
      // False when the reply never started (for example the provider was not ready).
      return started;
    },
    [conversationId, projectId, queryClient],
  );

  const cancel = useCallback(async () => {
    if (!conversationId) return;
    try {
      await cancelTurn(projectId, conversationId);
    } catch (caught) {
      setChat(chatKey(projectId, conversationId), (current) => ({
        ...current,
        error: errorMessage(caught),
      }));
    } finally {
      await queryClient.invalidateQueries({ queryKey: conversationsKey(projectId) });
    }
  }, [conversationId, projectId, queryClient]);

  return {
    live: entry.live,
    error: entry.error,
    send,
    cancel,
    streaming: entry.live?.status === "streaming",
  };
}

/*
 * Per-project assistant view state (open conversation, provider and model for new
 * conversations, the unsent draft, attached references). Module-level for the same
 * reason as the stream: switching Studio and Agent Only must not lose any of it.
 */

/** A project item attached to a message as text context. Never audio. */
export type AssistantAttachment =
  { kind: "track"; id: number; name: string } | { kind: "render"; id: string; name: string };

export interface AssistantViewState {
  /** null: the latest conversation; "new": an empty one that starts on send. */
  conversationId: string | null;
  provider: ProviderId | null;
  /** null: the provider's default model. */
  model: string | null;
  draft: string;
  attachments: AssistantAttachment[];
}

const DEFAULT_VIEW: AssistantViewState = {
  conversationId: null,
  provider: null,
  model: null,
  draft: "",
  attachments: [],
};
const views = new Map<string, AssistantViewState>();
const viewListeners = new Set<() => void>();

function subscribeViews(listener: () => void) {
  viewListeners.add(listener);
  return () => viewListeners.delete(listener);
}

export function useAssistantView(projectId: string) {
  const view = useSyncExternalStore(subscribeViews, () => views.get(projectId) ?? DEFAULT_VIEW);
  const update = useCallback(
    (patch: Partial<AssistantViewState>) => {
      views.set(projectId, { ...(views.get(projectId) ?? DEFAULT_VIEW), ...patch });
      for (const listener of viewListeners) listener();
    },
    [projectId],
  );
  return [view, update] as const;
}
