import { isAudioFileName } from "./audio";
import { request } from "./client";
import type { ImportCommitInput, ImportInspection, ImportReport, ImportResult } from "./types";

/** A file with its path inside the folder it was chosen from. */
export interface ChosenFile {
  path: string;
  file: File;
}

const PROJECT_EXTENSIONS = [".rpp", ".als", ".dawproject"];
export const PROJECT_ACCEPT = PROJECT_EXTENSIONS.join(",");

const extensionOf = (name: string) => name.slice(name.lastIndexOf(".")).toLowerCase();

export const isProjectFile = (path: string) => PROJECT_EXTENSIONS.includes(extensionOf(path));
export const isArchive = (path: string) => extensionOf(path) === ".zip";

/** What an import can use. Presets, plugin states, and videos stay on the user's disk. */
export function isImportable(path: string): boolean {
  if (path.split("/").some((part) => part.startsWith(".") || part === "__MACOSX")) return false;
  return isAudioFileName(path) || isProjectFile(path) || isArchive(path);
}

function toFormData(files: ChosenFile[]): FormData {
  const formData = new FormData();
  for (const { path, file } of files) {
    formData.append("files", file, file.name);
    formData.append("paths", path);
  }
  return formData;
}

/** Copy the files to the server and look at them. Nothing is imported yet. */
export function inspectImport(files: ChosenFile[]): Promise<ImportInspection> {
  return request("/api/imports", { method: "POST", formData: toFormData(files) });
}

export function addImportFiles(id: string, files: ChosenFile[]): Promise<ImportInspection> {
  return request(`/api/imports/${id}/files`, { method: "POST", formData: toFormData(files) });
}

export function relinkImport(
  id: string,
  relink: Record<string, string>,
): Promise<ImportInspection> {
  return request(`/api/imports/${id}/relink`, { method: "POST", json: { relink } });
}

export function commitImport(id: string, input: ImportCommitInput): Promise<ImportResult> {
  return request(`/api/imports/${id}/commit`, { method: "POST", json: input });
}

export function discardImport(id: string): Promise<void> {
  return request(`/api/imports/${id}`, { method: "DELETE" });
}

export function getImportReport(
  projectId: string,
  sessionId: number,
  signal?: AbortSignal,
): Promise<ImportReport | null> {
  return request(`/api/projects/${projectId}/sessions/${sessionId}/import-report`, { signal });
}
