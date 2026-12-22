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
