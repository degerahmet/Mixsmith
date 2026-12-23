import { request } from "./client";
import type {
  AnalysisReport,
  Bus,
  BusUpdate,
  MaskingReport,
  MasterBus,
  MasterBusInput,
  Render,
  NamedSection,
  RenderInput,
  StructureRead,
  Track,
  TrackImportResult,
  TrackUpdate,
  WaveformPeaks,
} from "./types";

const BASE_URL = import.meta.env.VITE_API_URL ?? "";

const projectPath = (projectId: string) => `/api/projects/${projectId}`;
const sessionPath = (projectId: string, sessionId: number) =>
  `${projectPath(projectId)}/sessions/${sessionId}`;

/** Supported import types, for the file picker. The backend validates contents too. */
export const AUDIO_ACCEPT = ".wav,.wave,.flac,.mp3,.aif,.aiff,.aifc";

export function isAudioFileName(name: string): boolean {
  const extension = name.slice(name.lastIndexOf(".")).toLowerCase();
  return AUDIO_ACCEPT.split(",").includes(extension);
}

export function listTracks(
  projectId: string,
  sessionId: number,
  signal?: AbortSignal,
): Promise<Track[]> {
  return request<Track[]>(`${sessionPath(projectId, sessionId)}/tracks`, { signal });
}

export function importTracks(
  projectId: string,
  sessionId: number,
  files: File[],
): Promise<TrackImportResult> {
  const formData = new FormData();
  for (const file of files) formData.append("files", file, file.name);
  return request<TrackImportResult>(`${sessionPath(projectId, sessionId)}/tracks`, {
    method: "POST",
    formData,
  });
}

export function updateTrack(
  projectId: string,
  trackId: number,
  input: TrackUpdate,
): Promise<Track> {
  return request<Track>(`${projectPath(projectId)}/tracks/${trackId}`, {
    method: "PATCH",
    json: input,
  });
}

export function deleteTrack(projectId: string, trackId: number): Promise<void> {
  return request<void>(`${projectPath(projectId)}/tracks/${trackId}`, { method: "DELETE" });
}

export function getWaveform(
  projectId: string,
  trackId: number,
  buckets: number,
  signal?: AbortSignal,
): Promise<WaveformPeaks> {
  return request<WaveformPeaks>(
    `${projectPath(projectId)}/tracks/${trackId}/waveform?buckets=${buckets}`,
    { signal },
  );
}

export function getTrackAnalysis(
  projectId: string,
  trackId: number,
  processed: boolean,
  signal?: AbortSignal,
): Promise<AnalysisReport> {
  return request<AnalysisReport>(
    `${projectPath(projectId)}/tracks/${trackId}/analysis?processed=${processed}`,
    { signal },
  );
}

/** URL of the copy (FLAC, or float WAV above full scale) the studio decodes for live playback. */
export function playbackUrl(projectId: string, trackId: number): string {
  return `${BASE_URL}${projectPath(projectId)}/tracks/${trackId}/playback`;
}

export function getMaster(
  projectId: string,
  sessionId: number,
  signal?: AbortSignal,
): Promise<MasterBus> {
  return request<MasterBus>(`${sessionPath(projectId, sessionId)}/master`, { signal });
}

export function updateMaster(
  projectId: string,
  sessionId: number,
  input: MasterBusInput,
): Promise<MasterBus> {
  return request<MasterBus>(`${sessionPath(projectId, sessionId)}/master`, {
    method: "PUT",
    json: input,
  });
}

export function listBuses(
  projectId: string,
  sessionId: number,
  signal?: AbortSignal,
): Promise<Bus[]> {
  return request<Bus[]>(`${sessionPath(projectId, sessionId)}/buses`, { signal });
}

export function createBus(projectId: string, sessionId: number, name: string): Promise<Bus> {
  return request<Bus>(`${sessionPath(projectId, sessionId)}/buses`, {
    method: "POST",
    json: { name },
  });
}

export function updateBus(
  projectId: string,
  sessionId: number,
  busId: string,
  input: BusUpdate,
): Promise<Bus> {
  return request<Bus>(`${sessionPath(projectId, sessionId)}/buses/${busId}`, {
    method: "PATCH",
    json: input,
  });
}

export function deleteBus(projectId: string, sessionId: number, busId: string): Promise<void> {
  return request<void>(`${sessionPath(projectId, sessionId)}/buses/${busId}`, {
    method: "DELETE",
  });
}

export function getStructure(
  projectId: string,
  sessionId: number,
  signal?: AbortSignal,
): Promise<StructureRead> {
  return request<StructureRead>(`${sessionPath(projectId, sessionId)}/structure`, { signal });
}

export function analyzeStructure(projectId: string, sessionId: number): Promise<StructureRead> {
  return request<StructureRead>(`${sessionPath(projectId, sessionId)}/structure`, {
    method: "POST",
  });
}

export function saveSections(
  projectId: string,
  sessionId: number,
  sections: NamedSection[],
): Promise<StructureRead> {
  return request<StructureRead>(`${sessionPath(projectId, sessionId)}/sections`, {
    method: "PUT",
    json: { sections },
  });
}

export function getMasking(
  projectId: string,
  sessionId: number,
  signal?: AbortSignal,
): Promise<MaskingReport> {
  return request<MaskingReport>(`${sessionPath(projectId, sessionId)}/masking`, { signal });
}

export function listRenders(
  projectId: string,
  sessionId: number,
  signal?: AbortSignal,
): Promise<Render[]> {
  return request<Render[]>(`${sessionPath(projectId, sessionId)}/renders`, { signal });
}

export function createRender(
  projectId: string,
  sessionId: number,
  input: RenderInput,
): Promise<Render> {
  return request<Render>(`${sessionPath(projectId, sessionId)}/renders`, {
    method: "POST",
    json: input,
  });
}

export function renderFileUrl(projectId: string, renderId: string): string {
  return `${BASE_URL}${projectPath(projectId)}/renders/${renderId}/file`;
}
