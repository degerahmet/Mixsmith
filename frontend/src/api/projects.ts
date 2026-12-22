import { request } from "./client";
import type {
  AudioSession,
  AudioSessionInput,
  Page,
  Project,
  ProjectDetail,
  ProjectInput,
  ProjectSettings,
} from "./types";

export const PROJECTS_PAGE_SIZE = 20;

export function listProjects(page: number, signal?: AbortSignal): Promise<Page<Project>> {
  const params = new URLSearchParams({
    limit: String(PROJECTS_PAGE_SIZE),
    offset: String((page - 1) * PROJECTS_PAGE_SIZE),
  });
  return request<Page<Project>>(`/api/projects?${params}`, { signal });
}

export function getProject(id: string, signal?: AbortSignal): Promise<ProjectDetail> {
  return request<ProjectDetail>(`/api/projects/${id}`, { signal });
}

export function createProject(input: ProjectInput): Promise<ProjectDetail> {
  return request<ProjectDetail>("/api/projects", { method: "POST", json: input });
}

export function updateProject(id: string, input: Partial<ProjectInput>): Promise<ProjectDetail> {
  return request<ProjectDetail>(`/api/projects/${id}`, { method: "PATCH", json: input });
}

export function deleteProject(id: string): Promise<void> {
  return request<void>(`/api/projects/${id}`, { method: "DELETE" });
}

export function updateProjectSettings(
  id: string,
  input: Partial<ProjectSettings>,
): Promise<ProjectSettings> {
  return request<ProjectSettings>(`/api/projects/${id}/settings`, { method: "PATCH", json: input });
}

export function createSession(projectId: string, input: AudioSessionInput): Promise<AudioSession> {
  return request<AudioSession>(`/api/projects/${projectId}/sessions`, {
    method: "POST",
    json: input,
  });
}
