import type { FeedbackInput, SoundDimension, Wish } from "../../api/types";

/** Labels of the sound dimensions, in the order they are shown. */
export const DIMENSIONS: { id: SoundDimension; label: string }[] = [
  { id: "vocal_presence", label: "Vocal presence" },
  { id: "vocal_warmth", label: "Vocal warmth" },
  { id: "bass", label: "Bass" },
  { id: "dynamics", label: "Dynamics" },
  { id: "compression", label: "Compression" },
  { id: "reverb", label: "Reverb" },
  { id: "stereo_width", label: "Stereo width" },
];

export function dimensionLabel(id: SoundDimension): string {
  return DIMENSIONS.find((dimension) => dimension.id === id)?.label ?? id;
}

/** none, more, less, none: one press each. */
export function nextWish(wishes: Wish[], dimension: SoundDimension): Wish[] {
  const rest = wishes.filter((wish) => !wish.startsWith(`${dimension}:`));
  if (wishes.includes(`${dimension}:more`)) return [...rest, `${dimension}:less`];
  if (wishes.includes(`${dimension}:less`)) return rest;
  return [...rest, `${dimension}:more`];
}

const LEGACY_KEY = "mixsmith.assistant.feedback";

function readLegacy(): Record<string, unknown> {
  try {
    const parsed = JSON.parse(localStorage.getItem(LEGACY_KEY) ?? "{}") as unknown;
    return typeof parsed === "object" && parsed !== null ? (parsed as Record<string, unknown>) : {};
  } catch {
    return {};
  }
}

/** Feedback that an earlier version kept in this browser, ready to save in the project. */
export function legacyFeedback(conversationId: string, messageId: string): FeedbackInput | null {
  const entry = readLegacy()[`${conversationId}:${messageId}`];
  if (typeof entry !== "object" || entry === null || !("rating" in entry)) return null;
  const comment = "comment" in entry && typeof entry.comment === "string" ? entry.comment : "";
  return {
    rating: entry.rating === "down" ? "dislike" : "like",
    kind: "creative",
    comment,
    wishes: [],
    conversation_id: conversationId,
  };
}

export function forgetLegacyFeedback(conversationId: string, messageId: string) {
  const store = readLegacy();
  delete store[`${conversationId}:${messageId}`];
  if (Object.keys(store).length === 0) localStorage.removeItem(LEGACY_KEY);
  else localStorage.setItem(LEGACY_KEY, JSON.stringify(store));
}
