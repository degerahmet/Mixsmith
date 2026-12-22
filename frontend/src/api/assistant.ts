import { request } from "./client";
import type {
  AssistantConfig,
  AssistantConfigUpdate,
  AssistantOverview,
  AssistantRun,
  Conversation,
  ConversationInput,
  ConversationSummary,
  MessageAccepted,
  MessageInput,
  ModelList,
  Preference,
  ProviderId,
} from "./types";

const BASE_URL = import.meta.env.VITE_API_URL ?? "";

export function getAssistantOverview(refresh = false, signal?: AbortSignal) {
  return request<AssistantOverview>(`/api/assistant${refresh ? "?refresh=true" : ""}`, { signal });
}

export function listModels(provider: ProviderId, signal?: AbortSignal) {
  return request<ModelList>(`/api/assistant/providers/${provider}/models`, { signal });
}

export function updateAssistantConfig(input: AssistantConfigUpdate) {
  return request<AssistantConfig>("/api/assistant/config", { method: "PATCH", json: input });
}

function conversationsPath(projectId: string) {
  return `/api/projects/${encodeURIComponent(projectId)}/assistant/conversations`;
}

export function listConversations(projectId: string, signal?: AbortSignal) {
  return request<ConversationSummary[]>(conversationsPath(projectId), { signal });
}

export function createConversation(projectId: string, input: ConversationInput = {}) {
  return request<Conversation>(conversationsPath(projectId), { method: "POST", json: input });
}

export function getConversation(projectId: string, id: string, signal?: AbortSignal) {
  return request<Conversation>(`${conversationsPath(projectId)}/${id}`, { signal });
}

export function deleteConversation(projectId: string, id: string) {
  return request<void>(`${conversationsPath(projectId)}/${id}`, { method: "DELETE" });
}

export function renameConversation(projectId: string, id: string, title: string) {
  return request<Conversation>(`${conversationsPath(projectId)}/${id}`, {
    method: "PATCH",
    json: { title },
  });
}

/** Save a message and start answering it. Follow the run with `followRun`. */
export function sendMessage(projectId: string, id: string, input: MessageInput) {
  return request<MessageAccepted>(`${conversationsPath(projectId)}/${id}/messages`, {
    method: "POST",
    json: input,
  });
}

export function cancelTurn(projectId: string, id: string) {
  return request<{ cancelled: boolean }>(`${conversationsPath(projectId)}/${id}/cancel`, {
    method: "POST",
  });
}

export function decideRun(
  projectId: string,
  id: string,
  runId: string,
  decision: "accept" | "reject",
) {
  return request<AssistantRun>(`${conversationsPath(projectId)}/${id}/runs/${runId}/${decision}`, {
    method: "POST",
  });
}

export function runEventsUrl(projectId: string, id: string, runId: string) {
  return `${BASE_URL}${conversationsPath(projectId)}/${id}/runs/${runId}/events`;
}

function preferencesPath(projectId: string) {
  return `/api/projects/${encodeURIComponent(projectId)}/assistant/preferences`;
}

export function listPreferences(projectId: string, signal?: AbortSignal) {
  return request<Preference[]>(preferencesPath(projectId), { signal });
}

export function confirmPreference(projectId: string, id: string, scope: "project" | "global") {
  return request<Preference>(`${preferencesPath(projectId)}/${id}/confirm`, {
    method: "POST",
    json: { scope },
  });
}

export function deletePreference(projectId: string, id: string) {
  return request<void>(`${preferencesPath(projectId)}/${id}`, { method: "DELETE" });
}
