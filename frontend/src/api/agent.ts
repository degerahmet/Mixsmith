// Agent orchestration API (backend: app/api/agent.py). Executions run in the background:
// start one, then follow it with getExecution or the event log (long-polled with `wait`).
import { request } from "./client";
import type {
  AgentConfig,
  AgentExecution,
  AgentExecutionCreate,
  AgentExecutionList,
  AgentStatus,
  EffectiveAgentConfig,
  ExecutionEventList,
  ExecutionPlanRead,
  ExecutionRoutingRead,
} from "./types";

function executionsPath(projectId: string) {
  return `/api/projects/${encodeURIComponent(projectId)}/agent/executions`;
}

function executionPath(projectId: string, executionId: string) {
  return `${executionsPath(projectId)}/${encodeURIComponent(executionId)}`;
}

export function startExecution(projectId: string, input: AgentExecutionCreate) {
  return request<AgentExecution>(executionsPath(projectId), { method: "POST", json: input });
}

export function listExecutions(
  projectId: string,
  { limit = 50, offset = 0 }: { limit?: number; offset?: number } = {},
  signal?: AbortSignal,
) {
  return request<AgentExecutionList>(
    `${executionsPath(projectId)}?limit=${limit}&offset=${offset}`,
    { signal },
  );
}

export function getExecution(projectId: string, executionId: string, signal?: AbortSignal) {
  return request<AgentExecution>(executionPath(projectId, executionId), { signal });
}

export function getExecutionPlan(projectId: string, executionId: string, signal?: AbortSignal) {
  return request<ExecutionPlanRead>(`${executionPath(projectId, executionId)}/plan`, { signal });
}

export function getExecutionRouting(projectId: string, executionId: string, signal?: AbortSignal) {
  return request<ExecutionRoutingRead>(`${executionPath(projectId, executionId)}/routing`, {
    signal,
  });
}

/** Events with a sequence number above `after`. With `wait` (seconds, at most 25) the
 * server holds the request until a newer event arrives or the execution ends. */
export function getExecutionEvents(
  projectId: string,
  executionId: string,
  { after = 0, wait = 0 }: { after?: number; wait?: number } = {},
  signal?: AbortSignal,
) {
  return request<ExecutionEventList>(
    `${executionPath(projectId, executionId)}/events?after=${after}&wait=${wait}`,
    { signal },
  );
}

export function approveExecution(projectId: string, executionId: string, planId: string) {
  return request<AgentExecution>(`${executionPath(projectId, executionId)}/approve`, {
    method: "POST",
    json: { plan_id: planId },
  });
}

export function rejectExecution(projectId: string, executionId: string, reason?: string) {
  return request<AgentExecution>(`${executionPath(projectId, executionId)}/reject`, {
    method: "POST",
    json: { reason: reason ?? null },
  });
}

export function cancelExecution(projectId: string, executionId: string) {
  return request<AgentExecution>(`${executionPath(projectId, executionId)}/cancel`, {
    method: "POST",
  });
}

export function revertExecution(projectId: string, executionId: string) {
  return request<AgentExecution>(`${executionPath(projectId, executionId)}/revert`, {
    method: "POST",
  });
}

export function getAgentStatus(refresh = false, signal?: AbortSignal) {
  return request<AgentStatus>(`/api/agent/status${refresh ? "?refresh=true" : ""}`, { signal });
}

export function getAgentResources(signal?: AbortSignal) {
  return request<Record<string, unknown>>("/api/agent/resources", { signal });
}

export function getAgentConfig(signal?: AbortSignal) {
  return request<EffectiveAgentConfig>("/api/agent/config", { signal });
}

export function updateAgentConfig(input: AgentConfig) {
  return request<EffectiveAgentConfig>("/api/agent/config", { method: "PATCH", json: input });
}
