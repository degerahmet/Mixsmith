import { useEffect } from "react";

import type { PlaybackController } from "../../audio/playback";

/**
 * Turn one version down by `attenuationDb` while a loudness-matched comparison is on.
 * The trim belongs to that version and comes after the meters: the listener's volume, the
 * mix, the measurements, and exports do not change.
 */
export function useLoudnessMatch(
  controller: PlaybackController,
  /** The louder version, or null when matching is off. */
  versionKey: string | null,
  attenuationDb: number,
) {
  useEffect(() => {
    if (versionKey === null) return;
    controller.setTrims({ [versionKey]: -Math.max(0, attenuationDb) });
    return () => controller.setTrims({});
  }, [controller, versionKey, attenuationDb]);
}
