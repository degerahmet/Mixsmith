/**
 * Sidebar mode, remembered on this machine. Content pages and the studio keep their own
 * choice: the studio starts compact so the workspace gets the room.
 */
import { useSyncExternalStore } from "react";

export type SidebarMode = "expanded" | "compact" | "hidden";
export type SidebarContext = "content" | "studio";

const MODES: readonly SidebarMode[] = ["expanded", "compact", "hidden"];
const KEYS: Record<SidebarContext, string> = {
  content: "mixsmith.sidebar.content",
  studio: "mixsmith.sidebar.studio",
};
const DEFAULTS: Record<SidebarContext, SidebarMode> = { content: "expanded", studio: "compact" };

export const SIDEBAR_WIDTH: Record<SidebarMode, number> = { expanded: 248, compact: 76, hidden: 0 };

function read(context: SidebarContext): SidebarMode {
  try {
    const value = localStorage.getItem(KEYS[context]);
    if ((MODES as readonly string[]).includes(value ?? "")) return value as SidebarMode;
    // The previous layout stored "1" for a collapsed sidebar.
    if (context === "content" && localStorage.getItem("mixsmith.sidebar") === "1") return "compact";
  } catch {
    // Blocked storage: use the default.
  }
  return DEFAULTS[context];
}

const state: Record<SidebarContext, SidebarMode> = {
  content: read("content"),
  studio: read("studio"),
};
const listeners = new Set<() => void>();

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function setSidebarMode(context: SidebarContext, mode: SidebarMode) {
  state[context] = mode;
  try {
    localStorage.setItem(KEYS[context], mode);
  } catch {
    // Not remembered, still applied.
  }
  for (const listener of listeners) listener();
}

/** Expanded, then compact, then hidden, then expanded again. */
export function cycleSidebarMode(context: SidebarContext) {
  const next = MODES[(MODES.indexOf(state[context]) + 1) % MODES.length]!;
  setSidebarMode(context, next);
}

export function useSidebarMode(context: SidebarContext): SidebarMode {
  return useSyncExternalStore(subscribe, () => state[context]);
}

/** Shortcut label for the sidebar toggle, matching the platform. */
export const SIDEBAR_SHORTCUT =
  typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform) ? "⌘B" : "Ctrl+B";
