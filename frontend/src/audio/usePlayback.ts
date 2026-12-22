import { useEffect, useRef } from "react";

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

/** Keep the position readouts fresh while paused (seeks from the studio) without a frame loop. */
export function usePositionTicker(update: () => void, playing: boolean, enabled: boolean) {
  useAnimationFrame(update, enabled && playing);
  useEffect(() => {
    if (!enabled || playing) return;
    const timer = window.setInterval(update, 250);
    return () => window.clearInterval(timer);
  }, [enabled, playing, update]);
}
