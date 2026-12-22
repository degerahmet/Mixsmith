import { useEffect, useRef, useState, useSyncExternalStore } from "react";

import { playbackUrl } from "../api/audio";
import type { Track } from "../api/types";
import { PlaybackEngine } from "./engine";

/** One playback engine for the studio, kept in step with the session's tracks. */
export function usePlayback(projectId: string, tracks: Track[], masterGainDb: number) {
  const [engine] = useState(() => new PlaybackEngine());
  const snapshot = useSyncExternalStore(engine.subscribe, engine.getSnapshot);

  useEffect(() => {
    engine.setTracks(
      tracks.map((track) => ({
        id: track.id,
        url: playbackUrl(projectId, track.id),
        duration: track.duration_seconds,
        offset: track.start_offset_seconds,
        gainDb: track.gain_db,
        pan: track.pan,
        mute: track.mute,
        solo: track.solo,
      })),
      masterGainDb,
    );
  }, [engine, projectId, tracks, masterGainDb]);

  // Close the audio context when leaving the studio. A later setTracks reopens it,
  // which keeps React's development double-mount working.
  useEffect(() => () => engine.dispose(), [engine]);

  return { engine, snapshot };
}

/** Run a callback on every animation frame while `active`. */
export function useAnimationFrame(callback: () => void, active = true) {
  const latest = useRef(callback);
  useEffect(() => {
    latest.current = callback;
  });
  useEffect(() => {
    if (!active) {
      latest.current();
      return;
    }
    let frame = 0;
    const loop = () => {
      latest.current();
      frame = requestAnimationFrame(loop);
    };
    frame = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(frame);
  }, [active]);
}
