import { useEffect, useRef } from "react";

import { dbToGain } from "../../audio/engine";
import { type PlaybackController, usePlaybackState } from "../../audio/playback";

/**
 * Temporarily lower the output volume by `attenuationDb` while a loudness-matched
 * comparison is on. The listener's own volume is remembered and put back when matching
 * is turned off or the page closes. Moving the volume during a match moves the
 * remembered volume with it.
 */
export function useLoudnessMatch(
  controller: PlaybackController,
  enabled: boolean,
  attenuationDb: number,
) {
  const { volume } = usePlaybackState();
  const base = useRef<number | null>(null);
  const applied = useRef<{ value: number; factor: number } | null>(null);

  // Restore the listener's volume when matching stops (or on unmount).
  useEffect(() => {
    if (!enabled) return;
    return () => {
      if (base.current !== null) controller.setVolume(base.current);
      base.current = null;
      applied.current = null;
    };
  }, [controller, enabled]);

  useEffect(() => {
    if (!enabled) return;
    const factor = dbToGain(-Math.max(0, attenuationDb));
    if (base.current === null) {
      base.current = volume;
    } else if (applied.current && Math.abs(volume - applied.current.value) > 1e-3) {
      // The volume was moved elsewhere (the transport): treat it as the new base.
      base.current = Math.min(1, volume / applied.current.factor);
    }
    const target = base.current * factor;
    if (Math.abs(target - volume) > 1e-4) controller.setVolume(target);
    applied.current = { value: controller.getState().volume, factor };
  }, [controller, enabled, attenuationDb, volume]);
}
