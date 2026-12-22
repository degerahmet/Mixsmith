import { useCallback } from "react";
import { useLocation, useNavigate } from "react-router";

import { usePlaybackState } from "../../audio/playback";
import { markOpened, useRecentProjects } from "../projects/recent";
import { requestWorkspaceMode } from "./workspaceMode";

/** The project the user is working on: the open studio, else what plays, else the last opened. */
export function useCurrentProjectId(): string | null {
  const { pathname } = useLocation();
  const playing = usePlaybackState().session?.projectId ?? null;
  const recent = useRecentProjects();
  const inStudio = /^\/studio\/([^/]+)/.exec(pathname)?.[1];
  return inStudio ?? playing ?? recent[0] ?? null;
}

/**
 * Talk to the AI engineer: open the current or last project's studio in Agent Only mode.
 * Without any project there is nothing to talk about yet, so it goes to the projects page.
 */
export function useOpenAssistant(): {
  open: (projectId?: string) => void;
  projectId: string | null;
} {
  const navigate = useNavigate();
  const projectId = useCurrentProjectId();
  const open = useCallback(
    (explicit?: string) => {
      const id = explicit ?? projectId;
      if (!id) {
        navigate("/projects");
        return;
      }
      requestWorkspaceMode("agent");
      markOpened(id);
      navigate(`/studio/${id}`);
    },
    [navigate, projectId],
  );
  return { open, projectId };
}
