/**
 * Small localStorage-backed id lists (favorites, recently opened). They stay on this
 * machine and re-render subscribers when they change.
 */
import { useSyncExternalStore } from "react";

export interface IdListStore {
  get: () => string[];
  set: (ids: string[]) => void;
  subscribe: (listener: () => void) => () => void;
}

export function createIdListStore(key: string, max = 200): IdListStore {
  const listeners = new Set<() => void>();
  let ids: string[] = read();

  function read(): string[] {
    try {
      const value: unknown = JSON.parse(localStorage.getItem(key) ?? "[]");
      return Array.isArray(value) ? value.filter((v): v is string => typeof v === "string") : [];
    } catch {
      return [];
    }
  }

  return {
    get: () => ids,
    set: (next) => {
      ids = next.slice(0, max);
      try {
        localStorage.setItem(key, JSON.stringify(ids));
      } catch {
        // Blocked storage only means the list is not remembered.
      }
      for (const listener of listeners) listener();
    },
    subscribe: (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
}

export function useIdList(store: IdListStore): string[] {
  return useSyncExternalStore(store.subscribe, store.get);
}
