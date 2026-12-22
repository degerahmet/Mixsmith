/**
 * Opening a project's studio in a given workspace mode. The studio workspace reads
 * localStorage "mixsmith.workspace.mode" when it opens; the event lets an already-open
 * studio switch without a reload.
 */
export const WORKSPACE_MODE_KEY = "mixsmith.workspace.mode";
export const WORKSPACE_MODE_EVENT = "mixsmith:workspace-mode";

export function requestWorkspaceMode(mode: "agent" | "studio") {
  try {
    localStorage.setItem(WORKSPACE_MODE_KEY, mode);
  } catch {
    // The studio opens in its default mode.
  }
  window.dispatchEvent(new CustomEvent(WORKSPACE_MODE_EVENT, { detail: mode }));
}
