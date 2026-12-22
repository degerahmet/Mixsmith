import { request } from "./client";
import type {
  Mastering,
  MasteringCandidate,
  MasteringCreateInput,
  MasteringEdit,
  MasteringProfile,
  MasteringSummary,
  MasterExport,
  MasterExportInput,
  PremasterReport,
  ReferenceComparison,
  ReferenceFile,
} from "./masteringTypes";
import type { WaveformPeaks } from "./types";

const BASE_URL = import.meta.env.VITE_API_URL ?? "";

const projectPath = (projectId: string) => `/api/projects/${projectId}`;
const itemPath = (projectId: string, id: string) => `${projectPath(projectId)}/mastering/${id}`;
const candidatePath = (projectId: string, id: string) =>
  `${projectPath(projectId)}/mastering-candidates/${id}`;
const exportPath = (projectId: string, id: string) =>
  `${projectPath(projectId)}/mastering-exports/${id}`;
const referencePath = (projectId: string, name: string) =>
  `${projectPath(projectId)}/references/${encodeURIComponent(name)}`;

export const listProfiles = (signal?: AbortSignal) =>
  request<MasteringProfile[]>("/api/mastering/profiles", { signal });

export const deleteProfile = (name: string) =>
  request<void>(`/api/mastering/profiles/${encodeURIComponent(name)}`, { method: "DELETE" });

export const saveProfile = (
  projectId: string,
  id: string,
  input: { name: string; description: string },
) =>
  request<MasteringProfile>(`${itemPath(projectId, id)}/profile`, { method: "POST", json: input });

export const listMasterings = (projectId: string, signal?: AbortSignal) =>
  request<MasteringSummary[]>(`${projectPath(projectId)}/mastering`, { signal });

export const createMastering = (projectId: string, input: MasteringCreateInput) =>
  request<Mastering>(`${projectPath(projectId)}/mastering`, { method: "POST", json: input });

export const getMastering = (projectId: string, id: string, signal?: AbortSignal) =>
  request<Mastering>(itemPath(projectId, id), { signal });

export const deleteMastering = (projectId: string, id: string) =>
  request<void>(itemPath(projectId, id), { method: "DELETE" });

/** Every settings change goes through here with the revision it was based on. */
export function editMastering(
  projectId: string,
  id: string,
  { kind, ...input }: MasteringEdit,
  revision: number,
): Promise<Mastering> {
  const path = itemPath(projectId, id);
  const json = { ...input, expected_revision: revision };
  switch (kind) {
    case "generate":
      return request(`${path}/generate`, { method: "POST", json });
    case "targets":
      return request(`${path}/targets`, { method: "PATCH", json });
    case "config":
      return request(`${path}/config`, { method: "PUT", json });
    case "add":
      return request(`${path}/effects`, { method: "POST", json });
    case "order":
      return request(`${path}/order`, { method: "PUT", json });
    case "undo":
      return request(`${path}/undo`, { method: "POST", json });
    case "update": {
      const { id: effectId, changes } = input as { id: string; changes: Record<string, unknown> };
      return request(`${path}/effects/${effectId}`, {
        method: "PATCH",
        json: { changes, expected_revision: revision },
      });
    }
    case "remove":
      return request(
        `${path}/effects/${(input as { id: string }).id}?expected_revision=${revision}`,
        { method: "DELETE" },
      );
    case "reset":
      return request(`${path}/effects/${(input as { id: string }).id}/reset`, {
        method: "POST",
        json: { expected_revision: revision },
      });
  }
}

export const createCandidate = (
  projectId: string,
  id: string,
  region?: { start_seconds: number; duration_seconds: number },
) =>
  request<MasteringCandidate>(`${itemPath(projectId, id)}/candidates`, {
    method: "POST",
    json: region ?? {},
  });

export const createAlternatives = (projectId: string, id: string) =>
  request<MasteringCandidate[]>(`${itemPath(projectId, id)}/alternatives`, {
    method: "POST",
    json: {},
  });

export const cancelCandidate = (projectId: string, id: string) =>
  request<MasteringCandidate>(`${candidatePath(projectId, id)}/cancel`, { method: "POST" });

export const deleteCandidate = (projectId: string, id: string) =>
  request<void>(candidatePath(projectId, id), { method: "DELETE" });

export const finalizeCandidate = (projectId: string, id: string, acceptStale: boolean) =>
  request<MasteringCandidate>(`${candidatePath(projectId, id)}/finalize`, {
    method: "POST",
    json: { accept_stale: acceptStale },
  });

export const createMasterExport = (
  projectId: string,
  candidateId: string,
  input: MasterExportInput,
) =>
  request<MasterExport>(`${candidatePath(projectId, candidateId)}/exports`, {
    method: "POST",
    json: input,
  });

export const cancelMasterExport = (projectId: string, id: string) =>
  request<MasterExport>(`${exportPath(projectId, id)}/cancel`, { method: "POST" });

export const listReferences = (projectId: string, signal?: AbortSignal) =>
  request<ReferenceFile[]>(`${projectPath(projectId)}/references`, { signal });

export function importReference(projectId: string, file: File): Promise<ReferenceFile> {
  const formData = new FormData();
  formData.append("file", file, file.name);
  return request<ReferenceFile>(`${projectPath(projectId)}/references`, {
    method: "POST",
    formData,
  });
}

export const getReferenceAnalysis = (projectId: string, name: string, signal?: AbortSignal) =>
  request<PremasterReport>(`${referencePath(projectId, name)}/analysis`, { signal });

export const getReferenceComparison = (projectId: string, id: string, signal?: AbortSignal) =>
  request<ReferenceComparison>(`${itemPath(projectId, id)}/reference-comparison`, { signal });

export const getMasterWaveform = (path: string, signal?: AbortSignal) =>
  request<WaveformPeaks>(path, { signal });

/** Paths of the waveforms, for `getMasterWaveform`. */
export const waveformPath = {
  source: (projectId: string, id: string) => `${itemPath(projectId, id)}/source/waveform`,
  candidate: (projectId: string, id: string) => `${candidatePath(projectId, id)}/waveform`,
  reference: (projectId: string, name: string) => `${referencePath(projectId, name)}/waveform`,
};

/** URLs the browser loads itself: audio for playback, downloads, and the JSON report. */
export const masteringUrl = {
  source: (projectId: string, id: string) => `${BASE_URL}${itemPath(projectId, id)}/source/file`,
  candidate: (projectId: string, id: string) => `${BASE_URL}${candidatePath(projectId, id)}/file`,
  report: (projectId: string, id: string) => `${BASE_URL}${candidatePath(projectId, id)}/report`,
  reference: (projectId: string, name: string) =>
    `${BASE_URL}${referencePath(projectId, name)}/file`,
  export: (projectId: string, id: string) => `${BASE_URL}${exportPath(projectId, id)}/file`,
};
