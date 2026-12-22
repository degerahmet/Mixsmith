/** Real project details for a list of ids (recent, favorites), sharing the detail cache. */
import { useQueries } from "@tanstack/react-query";
import { useEffect } from "react";

import { ApiError } from "../../api/client";
import { getProject } from "../../api/projects";
import type { ProjectDetail } from "../../api/types";

export function useProjectDetails(
  ids: string[],
  onMissing?: (id: string) => void,
): { projects: ProjectDetail[]; pending: boolean } {
  const results = useQueries({
    queries: ids.map((id) => ({
      queryKey: ["projects", "detail", id],
      queryFn: ({ signal }: { signal: AbortSignal }) => getProject(id, signal),
      retry: false,
      staleTime: 30_000,
    })),
  });

  // Forget projects that no longer exist.
  const missing = results
    .map((result, index) =>
      result.error instanceof ApiError && result.error.status === 404 ? ids[index] : undefined,
    )
    .filter((id): id is string => id !== undefined)
    .join(",");
  useEffect(() => {
    if (!missing || !onMissing) return;
    for (const id of missing.split(",")) onMissing(id);
  }, [missing, onMissing]);

  return {
    projects: results.flatMap((result) => (result.data ? [result.data] : [])),
    pending: results.some((result) => result.isPending),
  };
}
