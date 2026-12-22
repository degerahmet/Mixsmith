import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import {
  approveExecution,
  cancelExecution,
  getAgentConfig,
  getAgentStatus,
  getExecution,
  getExecutionEvents,
  listExecutions,
  rejectExecution,
  revertExecution,
  startExecution,
  updateAgentConfig,
} from "../api/agent";
import type { AgentConfig, AgentExecutionCreate, ExecutionState } from "../api/types";
import { RESTING_EXECUTION_STATES } from "../api/types";

const agentKey = ["agent"] as const;
// Executions live under ["projects"], so project mutations refresh them too.
const executionsKey = (projectId: string) => ["projects", "detail", projectId, "agent"] as const;

// How often a running execution is re-read. Resting executions are not polled.
const ACTIVE_POLL_MS = 1000;

function isResting(state: ExecutionState | undefined) {
  return state !== undefined && RESTING_EXECUTION_STATES.includes(state);
}

export function useAgentStatus() {
  return useQuery({
    queryKey: [...agentKey, "status"],
    queryFn: ({ signal }) => getAgentStatus(false, signal),
  });
}

export function useAgentConfig() {
  return useQuery({
    queryKey: [...agentKey, "config"],
    queryFn: ({ signal }) => getAgentConfig(signal),
  });
}

export function useUpdateAgentConfig() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: AgentConfig) => updateAgentConfig(input),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: agentKey });
      void queryClient.invalidateQueries({ queryKey: ["assistant"] });
    },
  });
}

export function useExecutions(projectId: string) {
  return useQuery({
    queryKey: [...executionsKey(projectId), "list"],
    queryFn: ({ signal }) => listExecutions(projectId, {}, signal),
  });
}

/** One execution, re-read every second until it rests (finished or awaiting approval). */
export function useExecution(projectId: string, executionId: string | null) {
  return useQuery({
    queryKey: [...executionsKey(projectId), "execution", executionId],
    queryFn: ({ signal }) => getExecution(projectId, executionId as string, signal),
    enabled: executionId !== null,
    refetchInterval: (query) => (isResting(query.state.data?.state) ? false : ACTIVE_POLL_MS),
  });
}

/** The execution's events after `after` (long-polls while it runs). */
export function useExecutionEvents(projectId: string, executionId: string | null, after = 0) {
  return useQuery({
    queryKey: [...executionsKey(projectId), "events", executionId, after],
    queryFn: ({ signal }) =>
      getExecutionEvents(projectId, executionId as string, { after, wait: 20 }, signal),
    enabled: executionId !== null,
  });
}

function useExecutionMutation<T>(fn: (input: T) => Promise<unknown>) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: () => {
      // Executions change the session: refresh the project, its tracks, and history.
      void queryClient.invalidateQueries({ queryKey: ["projects"] });
    },
  });
}

export function useStartExecution(projectId: string) {
  return useExecutionMutation((input: AgentExecutionCreate) => startExecution(projectId, input));
}

export function useApproveExecution(projectId: string) {
  return useExecutionMutation((input: { executionId: string; planId: string }) =>
    approveExecution(projectId, input.executionId, input.planId),
  );
}

export function useRejectExecution(projectId: string) {
  return useExecutionMutation((input: { executionId: string; reason?: string }) =>
    rejectExecution(projectId, input.executionId, input.reason),
  );
}

export function useCancelExecution(projectId: string) {
  return useExecutionMutation((executionId: string) => cancelExecution(projectId, executionId));
}

export function useRevertExecution(projectId: string) {
  return useExecutionMutation((executionId: string) => revertExecution(projectId, executionId));
}
