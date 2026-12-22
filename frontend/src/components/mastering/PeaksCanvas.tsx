import { useEffect, useRef } from "react";

import type { WaveformPeaks } from "../../api/types";
import { usePreferences } from "../../design/preferencesContext";

/** Peaks drawn on a canvas in the element's text color. Sizes itself to its parent. */
export function PeaksCanvas({ peaks }: { peaks: WaveformPeaks }) {
  const ref = useRef<HTMLCanvasElement>(null);
  const { resolvedTheme } = usePreferences();

  useEffect(() => {
    const canvas = ref.current;
    if (!canvas) return;
    function draw() {
      if (!canvas) return;
      const width = canvas.clientWidth;
      const height = canvas.clientHeight;
      const context = width > 0 && height > 0 ? canvas.getContext("2d") : null;
      if (!context) return;
      const ratio = window.devicePixelRatio || 1;
      canvas.width = Math.round(width * ratio);
      canvas.height = Math.round(height * ratio);
      context.scale(ratio, ratio);
      context.fillStyle = getComputedStyle(canvas).color;
      const step = 3;
      const columns = Math.floor(width / step);
      const middle = height / 2;
      for (let column = 0; column < columns; column++) {
        const from = Math.floor((column / columns) * peaks.buckets);
        const to = Math.max(from + 1, Math.floor(((column + 1) / columns) * peaks.buckets));
        let high = 0;
        let low = 0;
        for (let channel = 0; channel < peaks.channels; channel++) {
          for (let i = from; i < to; i++) {
            high = Math.max(high, peaks.max[channel]?.[i] ?? 0);
            low = Math.min(low, peaks.min[channel]?.[i] ?? 0);
          }
        }
        // Full scale fills the lane, so loudness differences stay visible.
        const top = middle - Math.min(1, high) * middle;
        const bottom = middle - Math.max(-1, low) * middle;
        context.fillRect(column * step, top, step - 1, Math.max(1, bottom - top));
      }
    }
    draw();
    const observer = new ResizeObserver(draw);
    observer.observe(canvas);
    return () => observer.disconnect();
  }, [peaks, resolvedTheme]);

  return <canvas ref={ref} className="mw-peaks" aria-hidden="true" />;
}
