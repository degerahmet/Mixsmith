import { useEffect, useRef } from "react";

import type { PlaybackEngine } from "../../audio/engine";

const BARS = 18;
/** Milliseconds between history steps. */
const STEP_MS = 70;

function toLevel(db: number): number {
  if (!Number.isFinite(db)) return 0;
  return Math.min(1, Math.max(0, (db + 54) / 54));
}

/**
 * A small scrolling history of the real master level: every bar is the loudest RMS of
 * one 70 ms step, newest on the right. It only moves while audio plays and rests flat
 * otherwise. The engine exposes levels, not a spectrum, so this shows level over time.
 */
export function LevelHistory({ engine, playing }: { engine: PlaybackEngine; playing: boolean }) {
  const root = useRef<HTMLSpanElement | null>(null);

  useEffect(() => {
    const element = root.current;
    if (!element) return;
    const bars = Array.from(element.children) as HTMLElement[];
    const history = new Array<number>(BARS).fill(0);
    const paint = () => {
      for (let i = 0; i < BARS; i++) bars[i]!.style.setProperty("--bar", history[i]!.toFixed(3));
    };
    if (!playing || document.hidden) {
      paint();
      return;
    }
    let frame = 0;
    let last = performance.now();
    let stepMax = 0;
    const tick = (now: number) => {
      for (const level of engine.masterLevels()) stepMax = Math.max(stepMax, toLevel(level.rmsDb));
      if (now - last >= STEP_MS) {
        last = now;
        history.shift();
        history.push(stepMax);
        stepMax = 0;
        paint();
      }
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => {
      cancelAnimationFrame(frame);
      history.fill(0);
      paint();
    };
  }, [engine, playing]);

  return (
    <span
      className="level-history"
      ref={root}
      data-playing={playing || undefined}
      aria-hidden="true"
    >
      {Array.from({ length: BARS }, (_, index) => (
        <span key={index} />
      ))}
    </span>
  );
}
