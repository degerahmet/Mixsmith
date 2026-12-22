import { useEffect, useRef } from "react";

import { usePreferences } from "../../design/preferencesContext";

/**
 * A waveform drawn on canvas from a seeded, made-up signal: for the design playground
 * only. Real tracks use peaks from the backend (see components/studio/Timeline).
 */
export function SyntheticWaveform({ seed = 1, height = 56 }: { seed?: number; height?: number }) {
  const canvas = useRef<HTMLCanvasElement | null>(null);
  const { resolvedTheme } = usePreferences();

  useEffect(() => {
    const element = canvas.current;
    if (!element) return;
    const draw = () => {
      const ratio = window.devicePixelRatio || 1;
      const width = element.clientWidth;
      element.width = Math.round(width * ratio);
      element.height = Math.round(height * ratio);
      const context = element.getContext("2d");
      if (!context) return;
      context.scale(ratio, ratio);
      context.clearRect(0, 0, width, height);
      context.fillStyle = getComputedStyle(element).getPropertyValue("--track").trim();
      let state = seed * 9301 + 49297;
      const random = () => {
        state = (state * 9301 + 49297) % 233280;
        return state / 233280;
      };
      const bars = Math.floor(width / 3);
      for (let i = 0; i < bars; i++) {
        const envelope = 0.35 + 0.65 * Math.abs(Math.sin((i / bars) * Math.PI * (2 + seed)));
        const amplitude = Math.max(0.06, envelope * (0.45 + random() * 0.55));
        const barHeight = amplitude * (height - 4);
        context.beginPath();
        context.roundRect(i * 3, (height - barHeight) / 2, 2, barHeight, 1);
        context.fill();
      }
    };
    draw();
    const observer = new ResizeObserver(draw);
    observer.observe(element);
    return () => observer.disconnect();
  }, [seed, height, resolvedTheme]);

  return (
    <canvas
      ref={canvas}
      className="synthetic-waveform"
      style={{ height }}
      role="img"
      aria-label="Synthetic waveform example"
    />
  );
}
