/**
 * Workspace state for the studio: mode (Studio or Agent Only), visible, collapsed, and
 * maximized panels, plus imperative access to the resizable groups and panels.
 *
 * Local UI state only (see design/workspaceLayout.ts): it never calls the API.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type {
  GroupImperativeHandle,
  PanelImperativeHandle,
  PanelSize,
} from "react-resizable-panels";

import {
  clearWorkspaceStorage,
  isWorkspaceMode,
  MODE_EVENT,
  defaultLayout,
  type GroupKey,
  type Layout,
  type LayoutItemId,
  type MaximizedState,
  type PanelId,
  PANEL_ORDER,
  readCollapsed,
  readExpandedSizes,
  readHidden,
  readMaximized,
  readMode,
  readPreviousStudio,
  type WorkspaceMode,
  writeCollapsed,
  writeExpandedSize,
  writeHidden,
  writeLayout,
  writeMaximized,
  writeMode,
  writePreviousStudio,
} from "../../../design/workspaceLayout";

const GROUP_KEYS: GroupKey[] = ["root", "center", "lower"];

/** setLayout throws when a saved layout does not match the group's panels; keep the current sizes then. */
function safeSetLayout(handle: GroupImperativeHandle, layout: Layout) {
  try {
    handle.setLayout(layout);
  } catch {
    // Stale or mismatched layout: the group keeps its own valid sizes.
  }
}

/** Mutable handles shared with the Group and Panel components (not React state). */
interface Handles {
  groups: Partial<Record<GroupKey, GroupImperativeHandle | null>>;
  panels: Partial<Record<LayoutItemId, PanelImperativeHandle | null>>;
  /** Current signature and item ids of each mounted group. */
  signatures: Partial<Record<GroupKey, { signature: string; ids: string[] }>>;
  /** Last expanded size (percentage) per panel, this visit. */
  lastSize: Partial<Record<PanelId, number>>;
}

export interface PanelBinding {
  id: LayoutItemId;
  panelRef: (handle: PanelImperativeHandle | null) => void;
  onResize: (size: PanelSize) => void;
}

export interface Workspace {
  mode: WorkspaceMode;
  setMode: (mode: WorkspaceMode) => void;
  hidden: ReadonlySet<PanelId>;
  isVisible: (id: PanelId) => boolean;
  toggleVisible: (id: PanelId) => void;
  collapsed: ReadonlySet<PanelId>;
  toggleCollapsed: (id: PanelId) => void;
  expand: (id: PanelId) => void;
  maximized: PanelId | undefined;
  toggleMaximized: (id: PanelId) => void;
  resetLayout: () => void;
  resetGroup: (group: GroupKey) => void;
  /** Visible item ids per group, in order. */
  ids: Record<GroupKey, string[]>;
  /** Bumped by Reset layout so groups re-apply their default sizes. */
  version: number;
  groupRef: (group: GroupKey) => (handle: GroupImperativeHandle | null) => void;
  groupHandle: (group: GroupKey) => GroupImperativeHandle | null | undefined;
  registerGroup: (group: GroupKey, signature: string, ids: string[]) => void;
  panel: (id: LayoutItemId) => PanelBinding;
}

function initialMode(): WorkspaceMode {
  const stored = readMode();
  if (stored) return stored;
  // Very small screens start in Agent Only; the full studio needs room.
  return typeof window !== "undefined" && window.innerWidth < 600 ? "agent" : "studio";
}

export function useWorkspace(): Workspace {
  const [mode, setModeState] = useState<WorkspaceMode>(initialMode);
  const [hidden, setHidden] = useState<ReadonlySet<PanelId>>(() => new Set(readHidden()));
  const [collapsed, setCollapsed] = useState<ReadonlySet<PanelId>>(() => new Set(readCollapsed()));
  const [maximizedState, setMaximizedState] = useState<MaximizedState | undefined>(readMaximized);
  const [version, setVersion] = useState(0);

  const handlesRef = useRef<Handles>({
    groups: {},
    panels: {},
    signatures: {},
    lastSize: {},
  });

  const [groupRefs] = useState(() => {
    const refs = {} as Record<GroupKey, (handle: GroupImperativeHandle | null) => void>;
    for (const key of GROUP_KEYS) {
      refs[key] = (handle) => {
        handlesRef.current.groups[key] = handle;
        if (!handle) delete handlesRef.current.signatures[key];
      };
    }
    return refs;
  });

  const [panelBindings] = useState(() => {
    const bindings = new Map<LayoutItemId, PanelBinding>();
    return (id: LayoutItemId): PanelBinding => {
      let binding = bindings.get(id);
      if (!binding) {
        binding = {
          id,
          panelRef: (handle) => {
            handlesRef.current.panels[id] = handle;
          },
          onResize: (size) => {
            if (!(PANEL_ORDER as string[]).includes(id)) return;
            const panelId = id as PanelId;
            const handle = handlesRef.current.panels[panelId];
            if (!handle) return;
            const isCollapsed = handle.isCollapsed();
            if (!isCollapsed) handlesRef.current.lastSize[panelId] = size.asPercentage;
            setCollapsed((current) => {
              if (isCollapsed === current.has(panelId)) return current;
              const next = new Set(current);
              if (isCollapsed) {
                next.add(panelId);
                const last = handlesRef.current.lastSize[panelId];
                if (last !== undefined) writeExpandedSize(panelId, last);
              } else next.delete(panelId);
              writeCollapsed(next);
              return next;
            });
          },
        };
        bindings.set(id, binding);
      }
      return binding;
    };
  });

  const ids = useMemo<Record<GroupKey, string[]>>(() => {
    if (mode === "agent") return { root: ["channels", "assistant"], center: [], lower: [] };
    const show = (id: PanelId) => !hidden.has(id);
    const lower = (["mixer", "inspector"] as PanelId[]).filter(show);
    const center = [...(show("timeline") ? ["timeline"] : []), ...(lower.length ? ["lower"] : [])];
    const root = [
      ...(show("channels") ? ["channels"] : []),
      ...(center.length ? ["center"] : []),
      ...(show("assistant") ? ["assistant"] : []),
    ];
    return { root, center, lower };
  }, [mode, hidden]);

  const snapshotLayouts = useCallback((): Record<string, Layout> => {
    const layouts: Record<string, Layout> = {};
    for (const key of GROUP_KEYS) {
      const handle = handlesRef.current.groups[key];
      const entry = handlesRef.current.signatures[key];
      if (handle && entry) layouts[entry.signature] = handle.getLayout();
    }
    return layouts;
  }, []);

  const applyLayouts = useCallback((layouts: Record<string, Layout>) => {
    for (const key of GROUP_KEYS) {
      const handle = handlesRef.current.groups[key];
      const entry = handlesRef.current.signatures[key];
      const layout = entry ? layouts[entry.signature] : undefined;
      if (handle && layout) safeSetLayout(handle, layout);
    }
  }, []);

  /** Save every mounted group's sizes after an imperative change (collapse, maximize...). */
  const persistSoon = useCallback(() => {
    requestAnimationFrame(() => {
      for (const [signature, layout] of Object.entries(snapshotLayouts())) {
        writeLayout(signature, layout);
      }
    });
  }, [snapshotLayouts]);

  const setMaximized = useCallback((state: MaximizedState | undefined) => {
    writeMaximized(state);
    setMaximizedState(state);
  }, []);

  const expand = useCallback(
    (id: PanelId) => {
      const handle = handlesRef.current.panels[id];
      if (!handle || !handle.isCollapsed()) return;
      handle.expand();
      const size = handlesRef.current.lastSize[id] ?? readExpandedSizes()[id];
      if (size !== undefined && size > 0) handle.resize(`${size}%`);
      persistSoon();
    },
    [persistSoon],
  );

  const toggleCollapsed = useCallback(
    (id: PanelId) => {
      const handle = handlesRef.current.panels[id];
      if (!handle) return;
      if (handle.isCollapsed()) expand(id);
      else {
        handle.collapse();
        persistSoon();
      }
    },
    [expand, persistSoon],
  );

  const toggleVisible = useCallback(
    (id: PanelId) => {
      setHidden((current) => {
        const next = new Set(current);
        if (next.has(id)) next.delete(id);
        else next.add(id);
        writeHidden(next);
        return next;
      });
      // A visibility change ends a maximized view (sizes stay where they are).
      setMaximized(undefined);
    },
    [setMaximized],
  );

  const toggleMaximized = useCallback(
    (id: PanelId) => {
      if (maximizedState?.panel === id) {
        applyLayouts(maximizedState.layouts);
        setMaximized(undefined);
        persistSoon();
        return;
      }
      // Switching targets keeps the layout from before the first maximize.
      const layouts = maximizedState ? maximizedState.layouts : snapshotLayouts();
      if (maximizedState) applyLayouts(maximizedState.layouts);
      const panels = handlesRef.current.panels;
      const open = (pid: LayoutItemId) => {
        const handle = panels[pid];
        if (handle?.isCollapsed()) handle.expand();
      };
      const shut = (pid: LayoutItemId) => {
        const handle = panels[pid];
        if (handle && !handle.isCollapsed()) handle.collapse();
      };
      if (id === "channels" || id === "assistant") {
        open(id);
        shut(id === "channels" ? "assistant" : "channels");
        // The center column cannot collapse: grow the panel as far as its constraints allow.
        panels[id]?.resize("100%");
      } else {
        shut("channels");
        shut("assistant");
        if (id === "timeline") {
          open("timeline");
          shut("lower");
        } else {
          open("lower");
          open(id);
          shut("timeline");
          shut(id === "mixer" ? "inspector" : "mixer");
        }
      }
      setMaximized({ panel: id, layouts });
      persistSoon();
    },
    [maximizedState, applyLayouts, snapshotLayouts, setMaximized, persistSoon],
  );

  const setMode = useCallback(
    (next: WorkspaceMode) => {
      if (next === mode) return;
      if (next === "agent") {
        const layouts = maximizedState ? maximizedState.layouts : snapshotLayouts();
        writePreviousStudio({ hidden: [...hidden], layouts });
        setMaximized(undefined);
      } else {
        const previous = readPreviousStudio();
        if (previous) {
          for (const [signature, layout] of Object.entries(previous.layouts)) {
            writeLayout(signature, layout);
          }
          const restored = new Set(previous.hidden);
          writeHidden(restored);
          setHidden(restored);
        }
      }
      writeMode(next);
      setModeState(next);
    },
    [mode, maximizedState, snapshotLayouts, hidden, setMaximized],
  );

  // The app shell (sidebar "Assistant") can switch an open studio into Agent Only.
  useEffect(() => {
    function onMode(event: Event) {
      const detail = (event as CustomEvent<unknown>).detail;
      if (isWorkspaceMode(detail)) setMode(detail);
    }
    window.addEventListener(MODE_EVENT, onMode);
    return () => window.removeEventListener(MODE_EVENT, onMode);
  }, [setMode]);

  const resetLayout = useCallback(() => {
    clearWorkspaceStorage();
    handlesRef.current.lastSize = {};
    setHidden(new Set());
    setCollapsed(new Set());
    setMaximizedState(undefined);
    setVersion((v) => v + 1);
  }, []);

  const resetGroup = useCallback(
    (group: GroupKey) => {
      const handle = handlesRef.current.groups[group];
      const entry = handlesRef.current.signatures[group];
      if (!handle || !entry) return;
      safeSetLayout(handle, defaultLayout(group, mode, entry.ids));
      persistSoon();
    },
    [mode, persistSoon],
  );

  const registerGroup = useCallback((group: GroupKey, signature: string, groupIds: string[]) => {
    handlesRef.current.signatures[group] = { signature, ids: groupIds };
  }, []);

  const groupRef = useCallback((group: GroupKey) => groupRefs[group], [groupRefs]);
  const groupHandle = useCallback((group: GroupKey) => handlesRef.current.groups[group], []);
  const isVisible = useCallback((id: PanelId) => !hidden.has(id), [hidden]);

  return {
    mode,
    setMode,
    hidden,
    isVisible,
    toggleVisible,
    collapsed,
    toggleCollapsed,
    expand,
    maximized: maximizedState?.panel,
    toggleMaximized,
    resetLayout,
    resetGroup,
    ids,
    version,
    groupRef,
    groupHandle,
    registerGroup,
    panel: panelBindings,
  };
}
