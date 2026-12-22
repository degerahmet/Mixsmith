import { type ReactNode, useState } from "react";

import { PlaybackContext, PlaybackController } from "./playback";

/** Holds the app's single playback controller above the router. */
export function PlaybackProvider({ children }: { children: ReactNode }) {
  const [controller] = useState(() => new PlaybackController());
  return <PlaybackContext value={controller}>{children}</PlaybackContext>;
}
