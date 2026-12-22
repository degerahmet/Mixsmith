import { type KeyboardEvent, type PointerEvent, useRef } from "react";

interface KnobProps {
  /** Visible label under the knob. */
  label: string;
  /** Fuller accessible name when the visible label needs context ("Compressor threshold"). */
  ariaLabel?: string;
  value: number;
  min: number;
  max: number;
  step: number;
  format: (value: number) => string;
  onPreview: (value: number) => void;
  onCommit: (value: number) => void;
  /** Double-click restores this value. */
  defaultValue?: number;
  /** Draw the arc from this value (0 for pan or gain) instead of from `min`. */
  origin?: number;
  size?: number;
  disabled?: boolean;
  /** Map values logarithmically (frequencies). */
  log?: boolean;
  /** Keep the label for screen readers only (dense strips show just the value). */
  hideLabel?: boolean;
  className?: string;
}

const SWEEP = 270;
const START = -135;
const DRAG_PIXELS = 180;

/**
 * A rotary control. Drag up or down (Shift for fine steps), use the arrow keys, Page Up and
 * Page Down for bigger steps, Home and End for the limits, and double-click to reset. It
 * is a role="slider", so screen readers announce the formatted value.
 */
export function Knob({
  label,
  ariaLabel,
  value,
  min,
  max,
  step,
  format,
  onPreview,
  onCommit,
  defaultValue,
  origin,
  size = 44,
  disabled,
  log = false,
  hideLabel = false,
  className,
}: KnobProps) {
  const drag = useRef<{ y: number; ratio: number } | null>(null);
  const pending = useRef<number | null>(null);

  const toRatio = (v: number) => {
    const clamped = Math.min(max, Math.max(min, v));
    if (log && min > 0) return Math.log(clamped / min) / Math.log(max / min);
    return (clamped - min) / (max - min || 1);
  };
  const fromRatio = (ratio: number) => {
    const r = Math.min(1, Math.max(0, ratio));
    const raw = log && min > 0 ? min * Math.pow(max / min, r) : min + r * (max - min);
    const snapped = Math.round(raw / step) * step;
    return Number(Math.min(max, Math.max(min, snapped)).toFixed(6));
  };

  const ratio = toRatio(value);
  const originRatio = origin === undefined ? 0 : toRatio(origin);

  function preview(next: number) {
    pending.current = next;
    onPreview(next);
  }

  function commit() {
    if (pending.current === null) return;
    onCommit(pending.current);
    pending.current = null;
  }

  function onPointerDown(event: PointerEvent<HTMLDivElement>) {
    if (disabled) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    event.currentTarget.focus();
    drag.current = { y: event.clientY, ratio };
  }

  function onPointerMove(event: PointerEvent<HTMLDivElement>) {
    if (!drag.current) return;
    const scale = event.shiftKey ? 4 : 1;
    const delta = (drag.current.y - event.clientY) / (DRAG_PIXELS * scale);
    const next = fromRatio(drag.current.ratio + delta);
    if (next !== value) preview(next);
  }

  function onPointerUp() {
    drag.current = null;
    commit();
  }

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (disabled) return;
    const big = Math.max(step, (max - min) / 10);
    let next: number | null = null;
    if (event.key === "ArrowUp" || event.key === "ArrowRight") next = value + step;
    else if (event.key === "ArrowDown" || event.key === "ArrowLeft") next = value - step;
    else if (event.key === "PageUp") next = value + big;
    else if (event.key === "PageDown") next = value - big;
    else if (event.key === "Home") next = min;
    else if (event.key === "End") next = max;
    if (next === null) return;
    event.preventDefault();
    if (log && (event.key.startsWith("Arrow") || event.key.startsWith("Page"))) {
      const up = event.key === "ArrowUp" || event.key === "ArrowRight" || event.key === "PageUp";
      const amount = event.key.startsWith("Page") ? 0.1 : 0.01;
      next = fromRatio(ratio + (up ? amount : -amount));
    }
    preview(Math.min(max, Math.max(min, Number(next.toFixed(6)))));
  }

  const radius = 15;
  const circumference = 2 * Math.PI * radius;
  const arc = (SWEEP / 360) * circumference;
  const a = Math.min(ratio, originRatio);
  const b = Math.max(ratio, originRatio);
  const angle = START + ratio * SWEEP;

  return (
    <div
      className={className ? `knob ${className}` : "knob"}
      data-disabled={disabled || undefined}
      style={{ width: size }}
    >
      <div
        className="knob-dial"
        role="slider"
        tabIndex={disabled ? -1 : 0}
        aria-label={ariaLabel ?? label}
        aria-valuemin={min}
        aria-valuemax={max}
        aria-valuenow={value}
        aria-valuetext={format(value)}
        aria-disabled={disabled || undefined}
        style={{ width: size, height: size }}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={onPointerUp}
        onKeyDown={onKeyDown}
        onKeyUp={commit}
        onBlur={commit}
        onDoubleClick={() => {
          if (defaultValue === undefined || disabled) return;
          preview(defaultValue);
          commit();
        }}
      >
        <svg viewBox="0 0 40 40" aria-hidden="true">
          <circle
            className="knob-track"
            cx="20"
            cy="20"
            r={radius}
            strokeDasharray={`${arc} ${circumference}`}
            transform="rotate(135 20 20)"
          />
          <circle
            className="knob-fill"
            cx="20"
            cy="20"
            r={radius}
            strokeDasharray={`${(b - a) * arc} ${circumference}`}
            strokeDashoffset={-a * arc}
            transform="rotate(135 20 20)"
          />
          <g transform={`rotate(${angle} 20 20)`}>
            <circle className="knob-cap" cx="20" cy="20" r="10.5" />
            <line className="knob-pointer" x1="20" y1="11.5" x2="20" y2="15.5" />
          </g>
        </svg>
      </div>
      <span className={hideLabel ? "knob-label visually-hidden" : "knob-label"}>{label}</span>
      <output className="knob-value tech">{format(value)}</output>
    </div>
  );
}
