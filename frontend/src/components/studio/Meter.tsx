import { useRef, useState } from "react";

import { CLIP_DB } from "../../audio/activity";
import type { Level } from "../../audio/engine";
import { useAnimationFrame } from "../../audio/usePlayback";

const FLOOR_DB = -60;
const HOLD_MS = 1200;

function toHeight(db: number): number {
  if (!Number.isFinite(db)) return 0;
  return Math.min(1, Math.max(0, (db - FLOOR_DB) / -FLOOR_DB));
}

/** Reveal the bottom part of a full-height gradient, so colors stay fixed to the scale. */
function clipTo(height: number): string {
  return `inset(${((1 - height) * 100).toFixed(2)}% 0 0 0)`;
}

interface MeterProps {
  read: () => Level[];
  active: boolean;
  label: string;
  /** Show the held peak as a number under the bars. */
  showPeak?: boolean;
  /**
   * Show a clip indicator that latches on the first peak at or above -0.1 dBFS and stays
   * lit until the user clicks it.
   */
  clipLatch?: boolean;
}

/**
 * Stereo peak meter fed from real Web Audio analysers. Bars show peak (solid) and RMS
 * (bright core); a marker holds the highest peak briefly. It writes straight to the
 * DOM each frame instead of re-rendering React at 60 fps. The clip latch re-renders only
 * when it changes state.
 */
export function Meter({ read, active, label, showPeak = false, clipLatch = false }: MeterProps) {
  const bars = useRef<(HTMLSpanElement | null)[]>([]);
  const cores = useRef<(HTMLSpanElement | null)[]>([]);
  const holds = useRef<(HTMLSpanElement | null)[]>([]);
  const peakText = useRef<HTMLSpanElement | null>(null);
  const held = useRef<{ db: number; at: number }[]>([
    { db: -Infinity, at: 0 },
    { db: -Infinity, at: 0 },
  ]);
  const [clipped, setClipped] = useState(false);
  const latched = useRef(false);

  useAnimationFrame(() => {
    const levels = read();
    const now = performance.now();
    let loudest = -Infinity;
    let peak = -Infinity;
    levels.forEach((level, index) => {
      const hold = held.current[index]!;
      if (level.peakDb >= hold.db || now - hold.at > HOLD_MS) {
        hold.db = level.peakDb;
        hold.at = now;
      }
      loudest = Math.max(loudest, hold.db);
      peak = Math.max(peak, level.peakDb);
      const bar = bars.current[index];
      const core = cores.current[index];
      const marker = holds.current[index];
      if (bar) {
        bar.style.clipPath = clipTo(toHeight(level.peakDb));
        bar.dataset.clip = level.peakDb >= 0 ? "true" : "false";
      }
      if (core) core.style.clipPath = clipTo(toHeight(level.rmsDb));
      if (marker) {
        marker.style.bottom = `${toHeight(hold.db) * 100}%`;
        marker.hidden = !Number.isFinite(hold.db);
      }
    });
    if (peakText.current) {
      peakText.current.textContent = Number.isFinite(loudest) ? loudest.toFixed(1) : "-inf";
      peakText.current.dataset.clip = loudest >= 0 ? "true" : "false";
    }
    if (clipLatch && !latched.current && peak >= CLIP_DB) {
      latched.current = true;
      setClipped(true);
    }
  }, active);

  return (
    <div className="meter">
      <div className="meter-bars" role="img" aria-label={`${label} level meter`}>
        {[0, 1].map((index) => (
          <span key={index} className="meter-channel">
            <span className="meter-bar" ref={(node) => void (bars.current[index] = node)} />
            <span className="meter-rms" ref={(node) => void (cores.current[index] = node)} />
            <span
              className="meter-hold"
              hidden
              ref={(node) => void (holds.current[index] = node)}
            />
          </span>
        ))}
      </div>
      {showPeak && <span className="meter-peak" ref={peakText} aria-hidden="true" />}
      {clipLatch && (
        <button
          type="button"
          className="meter-clip"
          data-clipped={clipped || undefined}
          aria-label={clipped ? `${label} clipped. Reset clip indicator` : `${label}: no clipping`}
          title={clipped ? "Clipped. Click to reset" : "No clipping"}
          disabled={!clipped}
          onClick={() => {
            latched.current = false;
            setClipped(false);
          }}
        >
          CLIP
        </button>
      )}
    </div>
  );
}
