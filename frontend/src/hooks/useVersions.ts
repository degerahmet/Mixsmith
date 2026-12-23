import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import type { RestoreInput, RevisionUpdate } from "../api/types";
import {
  cleanupPreviews,
  compareRevisions,
  listRevisions,
  renderRevisionPreview,
  restoreRevision,
  updateRevision,
} from "../api/versions";

// Under ["projects"], so every saved edit refreshes the history too.
const revisionsKey = (projectId: string, sessionId: number) =>
  ["projects", "detail", projectId, "session", sessionId, "revisions"] as const;

export function useRevisions(projectId: string, sessionId: number, limit: number) {
  return useQuery({
    queryKey: [...revisionsKey(projectId, sessionId), limit],
    queryFn: ({ signal }) => listRevisions(projectId, sessionId, limit, signal),
    placeholderData: keepPreviousData,
    // Poll while a preview renders, then stop.
    refetchInterval: (query) =>
      query.state.data?.items.some((item) => item.preview.state === "rendering") ? 1000 : false,
  });
}

export function useRevisionComparison(
  projectId: string,
  sessionId: number,
  a: string | null,
  b: string | null,
) {
  return useQuery({
    queryKey: [...revisionsKey(projectId, sessionId), "compare", a, b],
    queryFn: ({ signal }) => compareRevisions(projectId, sessionId, a!, b!, signal),
    enabled: a !== null && b !== null && a !== b,
    refetchInterval: (query) =>
      [query.state.data?.a, query.state.data?.b].some((r) => r?.preview.state === "rendering")
        ? 1000
        : false,
  });
}

export function useRevisionActions(projectId: string, sessionId: number) {
  const queryClient = useQueryClient();
  const onSettled = () => queryClient.invalidateQueries({ queryKey: ["projects"] });
  const update = useMutation({
    mutationFn: ({ id, input }: { id: string; input: RevisionUpdate }) =>
      updateRevision(projectId, sessionId, id, input),
    onSettled,
  });
  const restore = useMutation({
    mutationFn: ({ id, input }: { id: string; input: RestoreInput }) =>
      restoreRevision(projectId, sessionId, id, input),
    onSettled,
  });
  const preview = useMutation({
    mutationFn: (id: string) => renderRevisionPreview(projectId, sessionId, id),
    onSettled,
  });
  const cleanup = useMutation({
    mutationFn: (dryRun: boolean) => cleanupPreviews(projectId, sessionId, dryRun),
    onSettled,
  });
  return { update, restore, preview, cleanup };
}
