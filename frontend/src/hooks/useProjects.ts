import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import {
  createProject,
  createSession,
  deleteProject,
  getProject,
  listProjects,
  updateProject,
  updateProjectSettings,
} from "../api/projects";
import type { AudioSessionInput, ProjectInput, ProjectSettings } from "../api/types";

const projectsKey = ["projects"] as const;
const projectKey = (id: string) => [...projectsKey, "detail", id] as const;

export function useProjects(page: number) {
  return useQuery({
    queryKey: [...projectsKey, "list", page],
    queryFn: ({ signal }) => listProjects(page, signal),
    // Keep showing the current page while the next one loads.
    placeholderData: keepPreviousData,
  });
}

export function useProject(id: string) {
  return useQuery({
    queryKey: projectKey(id),
    queryFn: ({ signal }) => getProject(id, signal),
  });
}

/** Every change to a project can affect the list order, so refresh all project queries. */
function useInvalidateProjects() {
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: projectsKey });
}

export function useCreateProject() {
  const invalidate = useInvalidateProjects();
  return useMutation({ mutationFn: createProject, onSuccess: invalidate });
}

export function useUpdateProject() {
  const invalidate = useInvalidateProjects();
  return useMutation({
    mutationFn: ({ id, input }: { id: string; input: Partial<ProjectInput> }) =>
      updateProject(id, input),
    onSuccess: invalidate,
  });
}

export function useDeleteProject() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: deleteProject,
    onSuccess: (_data, id) => {
      queryClient.removeQueries({ queryKey: projectKey(id) });
      return queryClient.invalidateQueries({ queryKey: projectsKey });
    },
  });
}

export function useUpdateProjectSettings(id: string) {
  const invalidate = useInvalidateProjects();
  return useMutation({
    mutationFn: (input: Partial<ProjectSettings>) => updateProjectSettings(id, input),
    onSuccess: invalidate,
  });
}

export function useCreateSession(projectId: string) {
  const invalidate = useInvalidateProjects();
  return useMutation({
    mutationFn: (input: AudioSessionInput) => createSession(projectId, input),
    onSuccess: invalidate,
  });
}
