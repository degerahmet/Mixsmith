import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import {
  cancelSeparation,
  createSeparation,
  getSeparationSupport,
  listSeparations,
} from "../api/separation";
import type { Separation } from "../api/types";

export const isSeparating = (job: Separation) =>
  job.status === "queued" || job.status === "running";

/** Whether vocal separation is installed. Asked again each time the dialog opens. */
export function useSeparationSupport(enabled: boolean) {
  return useQuery({
    queryKey: ["separation-support"],
    queryFn: ({ signal }) => getSeparationSupport(signal),
    enabled,
    staleTime: 0,
    // Wait for a model that the setup is still downloading.
    refetchInterval: (query) => (query.state.data?.downloading ? 3000 : false),
  });
}

export function useSeparations(projectId: string, sessionId: number) {
  return useQuery({
    queryKey: ["projects", "detail", projectId, "session", sessionId, "separations"],
    queryFn: ({ signal }) => listSeparations(projectId, sessionId, signal),
    // Poll while a job is queued or running, then stop.
    refetchInterval: (query) => (query.state.data?.some(isSeparating) ? 1000 : false),
  });
}

export function useCreateSeparation(projectId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (trackId: number) => createSeparation(projectId, trackId),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["projects"] }),
  });
}

export function useCancelSeparation(projectId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => cancelSeparation(projectId, id),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["projects"] }),
  });
}
