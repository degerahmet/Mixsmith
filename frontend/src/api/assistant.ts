import { ApiError, request } from "./client";
import type {
  AgentEvent,
  AssistantConfig,
  AssistantConfigUpdate,
  AssistantOverview,
  Conversation,
  ConversationInput,
  ConversationSummary,
  ModelList,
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

export function cancelTurn(projectId: string, id: string) {
  return request<{ cancelled: boolean }>(`${conversationsPath(projectId)}/${id}/cancel`, {
    method: "POST",
  });
}

/**
 * Send a message and call `onEvent` for each event of the streamed reply (NDJSON).
 * Errors found before the stream starts reject with an ApiError.
 */
export async function sendMessage(
  projectId: string,
  id: string,
  content: string,
  onEvent: (event: AgentEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  let response: Response;
  try {
    response = await fetch(`${BASE_URL}${conversationsPath(projectId)}/${id}/messages`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ content }),
      signal,
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError(0, "Could not reach the server. Check your connection and try again.");
  }
  if (!response.ok || !response.body) {
    let detail = `Request failed with status ${response.status}`;
    try {
      const data: unknown = await response.json();
      if (typeof data === "object" && data !== null && "detail" in data) {
        if (typeof data.detail === "string") detail = data.detail;
      }
    } catch {
      // Not JSON; keep the generic message.
    }
    throw new ApiError(response.status, detail);
  }

  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += value;
    let newline = buffer.indexOf("\n");
    while (newline >= 0) {
      const line = buffer.slice(0, newline).trim();
      buffer = buffer.slice(newline + 1);
      if (line) onEvent(JSON.parse(line) as AgentEvent);
      newline = buffer.indexOf("\n");
    }
  }
  if (buffer.trim()) onEvent(JSON.parse(buffer) as AgentEvent);
}
