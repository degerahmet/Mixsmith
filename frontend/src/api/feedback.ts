import { request } from "./client";
import type {
  Feedback,
  FeedbackInput,
  FeedbackTarget,
  PreferenceInput,
  PreferenceSuggestion,
  SoundProfile,
} from "./types";

const base = (projectId: string) => `/api/projects/${projectId}/feedback`;

export function listFeedback(projectId: string, signal?: AbortSignal): Promise<Feedback[]> {
  return request(base(projectId), { signal });
}

export function saveFeedback(
  projectId: string,
  target: FeedbackTarget,
  targetId: string,
  input: FeedbackInput,
): Promise<Feedback> {
  return request(`${base(projectId)}/${target}/${targetId}`, { method: "PUT", json: input });
}

export function deleteFeedback(
  projectId: string,
  target: FeedbackTarget,
  targetId: string,
): Promise<void> {
  return request(`${base(projectId)}/${target}/${targetId}`, { method: "DELETE" });
}

export function getSoundProfile(signal?: AbortSignal): Promise<SoundProfile> {
  return request("/api/preferences", { signal });
}

export function savePreference(input: PreferenceInput): Promise<SoundProfile> {
  return request("/api/preferences", { method: "PUT", json: input });
}

export function deletePreference(id: number): Promise<SoundProfile> {
  return request(`/api/preferences/${id}`, { method: "DELETE" });
}

export function resetSoundProfile(): Promise<SoundProfile> {
  return request("/api/preferences", { method: "DELETE" });
}

export function decideSuggestion(
  { scope, project_id, dimension }: PreferenceSuggestion,
  confirm: boolean,
): Promise<SoundProfile> {
  return request("/api/preferences/suggestions", {
    method: "POST",
    json: { scope, project_id, dimension, confirm },
  });
}
