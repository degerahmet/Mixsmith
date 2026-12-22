/**
 * Like or dislike feedback on assistant replies. The backend has no feedback endpoint,
 * so it is saved on this device only (localStorage), keyed by conversation and message.
 * Nothing is sent anywhere.
 */
import { useCallback, useSyncExternalStore } from "react";

export interface MessageFeedback {
  rating: "up" | "down";
  comment: string;
  saved_at: string;
}

const STORAGE_KEY = "mixsmith.assistant.feedback";
type Store = Record<string, MessageFeedback>;
const listeners = new Set<() => void>();
let store: Store = read();

function read(): Store {
  try {
    const parsed = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "{}") as unknown;
    return typeof parsed === "object" && parsed !== null ? (parsed as Store) : {};
  } catch {
    return {};
  }
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function useMessageFeedback(conversationId: string, messageId: string) {
  const key = `${conversationId}:${messageId}`;
  const value = useSyncExternalStore(subscribe, () => store[key]);
  const save = useCallback(
    (next: Omit<MessageFeedback, "saved_at"> | null) => {
      const copy = { ...store };
      if (next === null) delete copy[key];
      else copy[key] = { ...next, saved_at: new Date().toISOString() };
      store = copy;
      try {
        localStorage.setItem(STORAGE_KEY, JSON.stringify(copy));
      } catch {
        // Storage full or blocked: the choice still shows until reload.
      }
      for (const listener of listeners) listener();
    },
    [key],
  );
  return [value, save] as const;
}
