/**
 * Studio workspace layout: which panels are shown, how big they are, and whether the studio
 * is in the full Studio layout or Agent Only mode.
 *
 * Pure local UI state, kept in localStorage on this machine (keys start with
 * "mixsmith.workspace."). It never calls the API and never touches a session revision.
 */

/** Panels with their own chrome (header with collapse, maximize, and close). */
export type PanelId = "channels" | "timeline" | "mixer" | "inspector" | "assistant";

/** Containers that only exist to hold other panels. */
export type ContainerId = "center" | "lower";

export type LayoutItemId = PanelId | ContainerId;

export type WorkspaceMode = "studio" | "agent";

/** Height in px of one track row, shared by the channel list and the timeline lanes. */
export const TRACK_ROW_HEIGHT = 72;
/** Height in px of the timeline ruler (and the channel list header above its rows). */
export const RULER_HEIGHT = 28;
/** With song sections above the time marks. */
export const RULER_HEIGHT_SECTIONS = 44;

/**
 * Resizable groups (react-resizable-panels Group ids):
 * - root:   horizontal [channels | center | assistant] (Agent Only: [channels | assistant])
 * - center: vertical   [timeline | lower]
 * - lower:  horizontal [mixer | inspector]
 */
export const GROUP_IDS = {
  root: "ws-root",
  center: "ws-center",
  lower: "ws-lower",
} as const;

export type GroupKey = keyof typeof GROUP_IDS;

/** Map of panel id to percentage (0..100), as react-resizable-panels uses it. */
export type Layout = Record<string, number>;

export const PANEL_LABELS: Record<PanelId, string> = {
  channels: "Channels",
  timeline: "Timeline",
  mixer: "Mixer",
  inspector: "Effects and analysis",
  assistant: "Assistant",
};

export const PANEL_ORDER: PanelId[] = ["channels", "timeline", "mixer", "inspector", "assistant"];

/** Default relative sizes; a group's default is these values for its visible items, scaled to 100. */
const DEFAULT_WEIGHTS: Record<GroupKey | "agent", Partial<Record<LayoutItemId, number>>> = {
  root: { channels: 17, center: 59, assistant: 24 },
  agent: { channels: 5, assistant: 95 },
  center: { timeline: 58, lower: 42 },
  lower: { mixer: 62, inspector: 38 },
};

export function defaultLayout(group: GroupKey, mode: WorkspaceMode, ids: string[]): Layout {
  const weights = DEFAULT_WEIGHTS[group === "root" && mode === "agent" ? "agent" : group];
  const values = ids.map((id) => weights[id as LayoutItemId] ?? 1);
  const total = values.reduce((sum, value) => sum + value, 0) || 1;
  const layout: Layout = {};
  ids.forEach((id, index) => {
    layout[id] = ((values[index] ?? 1) / total) * 100;
  });
  return layout;
}

/** A stored layout only applies to the same set of visible items in the same mode. */
export function layoutSignature(group: GroupKey, mode: WorkspaceMode, ids: string[]): string {
  return `${group}.${group === "root" ? mode : "studio"}.${ids.join("+")}`;
}

const PREFIX = "mixsmith.workspace.";

export const STORAGE_KEYS = {
  mode: `${PREFIX}mode`,
  hidden: `${PREFIX}hidden`,
  collapsed: `${PREFIX}collapsed`,
  expanded: `${PREFIX}expanded`,
  previousStudio: `${PREFIX}previousStudio`,
  maximized: `${PREFIX}maximized`,
  layout: (signature: string) => `${PREFIX}layout.${signature}`,
} as const;

function read<T>(key: string, check: (value: unknown) => value is T): T | undefined {
  try {
    const raw = localStorage.getItem(key);
    if (raw === null) return undefined;
    const value: unknown = JSON.parse(raw);
    return check(value) ? value : undefined;
  } catch {
    return undefined;
  }
}

function write(key: string, value: unknown) {
  try {
    if (value === undefined || value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // Storage blocked or full: the layout still works for this visit.
  }
}

function isPanelId(value: unknown): value is PanelId {
  return typeof value === "string" && (PANEL_ORDER as string[]).includes(value);
}

function isPanelList(value: unknown): value is PanelId[] {
  return Array.isArray(value) && value.every(isPanelId);
}

function isLayout(value: unknown): value is Layout {
  return (
    typeof value === "object" &&
    value !== null &&
    !Array.isArray(value) &&
    Object.values(value).every((size) => typeof size === "number" && Number.isFinite(size))
  );
}

function isLayoutMap(value: unknown): value is Record<string, Layout> {
  return (
    typeof value === "object" &&
    value !== null &&
    !Array.isArray(value) &&
    Object.values(value).every(isLayout)
  );
}

/** Window event the app shell dispatches (detail "agent" | "studio") to switch modes. */
export const MODE_EVENT = "mixsmith:workspace-mode";

export function isWorkspaceMode(value: unknown): value is WorkspaceMode {
  return value === "studio" || value === "agent";
}

/** Stored as the plain string (the app shell writes it the same way). */
export function readMode(): WorkspaceMode | undefined {
  try {
    const raw = localStorage.getItem(STORAGE_KEYS.mode);
    if (raw === null) return undefined;
    const value = raw.replace(/"/g, "");
    return isWorkspaceMode(value) ? value : undefined;
  } catch {
    return undefined;
  }
}

export function writeMode(mode: WorkspaceMode) {
  try {
    localStorage.setItem(STORAGE_KEYS.mode, mode);
  } catch {
    // Storage blocked: the mode still applies for this visit.
  }
}

export function readHidden(): PanelId[] {
  return read(STORAGE_KEYS.hidden, isPanelList) ?? [];
}

export function writeHidden(hidden: Iterable<PanelId>) {
  write(STORAGE_KEYS.hidden, [...hidden]);
}

export function readCollapsed(): PanelId[] {
  return read(STORAGE_KEYS.collapsed, isPanelList) ?? [];
}

export function writeCollapsed(collapsed: Iterable<PanelId>) {
  write(STORAGE_KEYS.collapsed, [...collapsed]);
}

/** Last size (percentage of its group) of each panel before it was collapsed. */
export function readExpandedSizes(): Layout {
  return read(STORAGE_KEYS.expanded, isLayout) ?? {};
}

export function writeExpandedSize(panel: PanelId, percent: number) {
  write(STORAGE_KEYS.expanded, { ...readExpandedSizes(), [panel]: percent });
}

export function readLayout(signature: string): Layout | undefined {
  return read(STORAGE_KEYS.layout(signature), isLayout);
}

export function writeLayout(signature: string, layout: Layout | undefined) {
  write(STORAGE_KEYS.layout(signature), layout);
}

/** The Studio layout to return to from Agent Only: visibility plus every group's sizes. */
export interface StudioSnapshot {
  hidden: PanelId[];
  /** Layout per signature (see layoutSignature). */
  layouts: Record<string, Layout>;
}

export function readPreviousStudio(): StudioSnapshot | undefined {
  return read(
    STORAGE_KEYS.previousStudio,
    (v): v is StudioSnapshot =>
      typeof v === "object" &&
      v !== null &&
      isPanelList((v as StudioSnapshot).hidden) &&
      isLayoutMap((v as StudioSnapshot).layouts),
  );
}

export function writePreviousStudio(snapshot: StudioSnapshot | undefined) {
  write(STORAGE_KEYS.previousStudio, snapshot);
}

/** The maximized panel and the layouts to restore (per signature). */
export interface MaximizedState {
  panel: PanelId;
  layouts: Record<string, Layout>;
}

export function readMaximized(): MaximizedState | undefined {
  return read(
    STORAGE_KEYS.maximized,
    (v): v is MaximizedState =>
      typeof v === "object" &&
      v !== null &&
      isPanelId((v as MaximizedState).panel) &&
      isLayoutMap((v as MaximizedState).layouts),
  );
}

export function writeMaximized(state: MaximizedState | undefined) {
  write(STORAGE_KEYS.maximized, state);
}

/** Forget every stored size, visibility, and mode choice (View > Reset layout). */
export function clearWorkspaceStorage() {
  try {
    const keys: string[] = [];
    for (let i = 0; i < localStorage.length; i++) {
      const key = localStorage.key(i);
      if (key?.startsWith(PREFIX) && key !== STORAGE_KEYS.mode) keys.push(key);
    }
    keys.forEach((key) => localStorage.removeItem(key));
  } catch {
    // Storage blocked: nothing to clear.
  }
}
