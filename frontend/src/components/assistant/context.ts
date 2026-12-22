import { createContext, useContext } from "react";

import type { Render, Track } from "../../api/types";
import { CATEGORY_COLORS, categoryFor, type TrackColorInfo } from "../../design/trackColors";

export interface AssistantContextValue {
  projectId: string;
  tracks: Track[];
  colorOf: (track: Track) => TrackColorInfo;
  /** Renders of the session shown, by id: the only renders cards may point at. */
  renders: Map<string, Render>;
}

/** Colors by category when the host passes no colorOf. */
export function defaultColorOf(track: Track): TrackColorInfo {
  const category = categoryFor(track);
  return { color: CATEGORY_COLORS[category], category, custom: false };
}

export const AssistantContext = createContext<AssistantContextValue>({
  projectId: "",
  tracks: [],
  colorOf: defaultColorOf,
  renders: new Map(),
});

export function useAssistantContext() {
  return useContext(AssistantContext);
}
