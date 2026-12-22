import { type KeyboardEvent, useRef } from "react";

interface FaderProps {
  label: string;
  value: number;
  min: number;
  max: number;
  step: number;
  /** Value restored on double-click. */
  defaultValue: number;
  orientation?: "vertical" | "horizontal";
  format: (value: number) => string;
  /** Called continuously while dragging, for live playback. */
  onPreview: (value: number) => void;
  /** Called once the gesture ends, to save. */
  onCommit: (value: number) => void;
  disabled?: boolean;
}

const COMMIT_KEYS = new Set([
  "ArrowUp",
  "ArrowDown",
  "ArrowLeft",
  "ArrowRight",
  "PageUp",
  "PageDown",
  "Home",
  "End",
]);

/** A range input that previews while moving and saves when the gesture ends. */
export function Fader({
  label,
  value,
  min,
  max,
  step,
  defaultValue,
  orientation = "horizontal",
  format,
  onPreview,
  onCommit,
  disabled,
}: FaderProps) {
  const pending = useRef<number | null>(null);

  function commit() {
    if (pending.current === null) return;
    onCommit(pending.current);
    pending.current = null;
  }

  return (
    <div className={`fader fader-${orientation}`}>
      <input
        type="range"
        aria-label={label}
        aria-valuetext={format(value)}
        min={min}
        max={max}
        step={step}
        value={Math.min(max, Math.max(min, value))}
        disabled={disabled}
        onChange={(event) => {
          const next = Number(event.target.value);
          pending.current = next;
          onPreview(next);
        }}
        onPointerUp={commit}
        onKeyUp={(event: KeyboardEvent) => {
          if (COMMIT_KEYS.has(event.key)) commit();
        }}
        onBlur={commit}
        onDoubleClick={() => {
          pending.current = defaultValue;
          onPreview(defaultValue);
          commit();
        }}
      />
      <output className="fader-value">{format(value)}</output>
    </div>
  );
}
