import { request } from "./client";
import type { Separation, SeparationSupport } from "./types";

export function getSeparationSupport(signal?: AbortSignal): Promise<SeparationSupport> {
  return request<SeparationSupport>("/api/audio/separation", { signal });
}

export function listSeparations(
  projectId: string,
  sessionId: number,
  signal?: AbortSignal,
): Promise<Separation[]> {
  return request<Separation[]>(`/api/projects/${projectId}/sessions/${sessionId}/separations`, {
    signal,
  });
}

export function createSeparation(projectId: string, trackId: number): Promise<Separation> {
  return request<Separation>(`/api/projects/${projectId}/tracks/${trackId}/separations`, {
    method: "POST",
  });
}

export function cancelSeparation(projectId: string, id: string): Promise<Separation> {
  return request<Separation>(`/api/projects/${projectId}/separations/${id}/cancel`, {
    method: "POST",
  });
}
