import { request } from "./client";
import type {
  CleanupResult,
  Render,
  RestoreInput,
  RestoreResult,
  Revision,
  RevisionComparison,
  RevisionPage,
  RevisionUpdate,
} from "./types";

const base = (projectId: string, sessionId: number) =>
  `/api/projects/${projectId}/sessions/${sessionId}`;

export function listRevisions(
  projectId: string,
  sessionId: number,
  limit: number,
  signal?: AbortSignal,
): Promise<RevisionPage> {
  return request(`${base(projectId, sessionId)}/revisions?limit=${limit}`, { signal });
}

export function updateRevision(
  projectId: string,
  sessionId: number,
  revisionId: string,
  input: RevisionUpdate,
): Promise<Revision> {
  return request(`${base(projectId, sessionId)}/revisions/${revisionId}`, {
    method: "PATCH",
    json: input,
  });
}

export function restoreRevision(
  projectId: string,
  sessionId: number,
  revisionId: string,
  input: RestoreInput,
): Promise<RestoreResult> {
  return request(`${base(projectId, sessionId)}/revisions/${revisionId}/restore`, {
    method: "POST",
    json: input,
  });
}

export function renderRevisionPreview(
  projectId: string,
  sessionId: number,
  revisionId: string,
): Promise<Render> {
  return request(`${base(projectId, sessionId)}/revisions/${revisionId}/preview`, {
    method: "POST",
  });
}

export function compareRevisions(
  projectId: string,
  sessionId: number,
  a: string,
  b: string,
  signal?: AbortSignal,
): Promise<RevisionComparison> {
  const query = new URLSearchParams({ a, b });
  return request(`${base(projectId, sessionId)}/revisions/compare?${query}`, { signal });
}

export function cleanupPreviews(
  projectId: string,
  sessionId: number,
  dryRun: boolean,
): Promise<CleanupResult> {
  return request(`${base(projectId, sessionId)}/previews/cleanup?dry_run=${dryRun}`, {
    method: "POST",
  });
}
