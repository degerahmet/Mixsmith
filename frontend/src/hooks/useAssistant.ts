import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useSyncExternalStore } from "react";

import {
  cancelTurn,
  confirmPreference,
  createConversation,
  decideRun,
  deleteConversation,
  deletePreference,
  getAssistantOverview,
  getConversation,
  listConversations,
  listModels,
  listPreferences,
  renameConversation,
  updateAssistantConfig,
} from "../api/assistant";
import { errorMessage } from "../api/client";
import type { Conversation, ConversationInput, ProviderId } from "../api/types";
import {
  attachRun,
  chatKey,
  conversationsKey,
  getChat,
  type OutgoingMessage,
  sendTurn,
  setChat,
  subscribeChats,
} from "./assistantRuns";

const assistantKey = ["assistant"] as const;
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

export function useRenameConversation(projectId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ id, title }: { id: string; title: string }) =>
      renameConversation(projectId, id, title),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: conversationsKey(projectId) }),
  });
}

/** Keep or undo what a run changed. */
export function useDecideRun(projectId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      conversationId,
      runId,
      decision,
    }: {
      conversationId: string;
      runId: string;
      decision: "accept" | "reject";
    }) => decideRun(projectId, conversationId, runId, decision),
    // Also after a refusal: the run or the session is not what the card shows.
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["projects"] }),
  });
}

export function usePreferences(projectId: string) {
  return useQuery({
    queryKey: [...conversationsKey(projectId), "preferences"],
    queryFn: ({ signal }) => listPreferences(projectId, signal),
  });
}

export function useAnswerPreference(projectId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ id, answer }: { id: string; answer: "project" | "global" | "no" }) => {
      if (answer === "no") await deletePreference(projectId, id);
      else await confirmPreference(projectId, id, answer);
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: conversationsKey(projectId) }),
  });
}

/**
 * Send messages to one conversation and follow the reply. When the run ends the saved
 * conversation is refetched, so the live turn is only shown while it runs. A run that is
 * already going (after a reload, or started in another window) is picked up.
 */
export function useAssistantChat(
  projectId: string,
  conversationId: string | null,
  // undefined while it loads.
  conversation: Conversation | undefined,
) {
  const queryClient = useQueryClient();
  const key = conversationId ? chatKey(projectId, conversationId) : null;
  const entry = useSyncExternalStore(subscribeChats, () => getChat(key));

  const activeRunId = conversation?.active_run_id ?? null;
  const question = conversation?.messages.find(
    (message) => message.run_id === activeRunId && message.role === "user",
  );
  useEffect(() => {
    if (!conversationId || !activeRunId || !question) return;
    attachRun(queryClient, projectId, conversationId, {
      id: activeRunId,
      prompt: question.content,
      selectedTrackIds: question.selected_track_ids,
    });
  }, [queryClient, projectId, conversationId, activeRunId, question]);

  const send = useCallback(
    (id: string, message: OutgoingMessage) => sendTurn(queryClient, projectId, id, message),
    [projectId, queryClient],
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
    }
  }, [conversationId, projectId]);

  return { live: entry.live, error: entry.error, send, cancel };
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

/** Put a text in the composer of a project. The user still has to send it. */
export function prefillAssistant(projectId: string, draft: string) {
  views.set(projectId, { ...(views.get(projectId) ?? DEFAULT_VIEW), draft });
  for (const listener of viewListeners) listener();
}
