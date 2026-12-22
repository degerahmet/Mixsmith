/** Form controls built on Radix primitives: slider, switch, checkbox. */
import {
  Checkbox as CheckboxPrimitive,
  Slider as SliderPrimitive,
  Switch as SwitchPrimitive,
} from "radix-ui";
import { type CSSProperties, type ReactNode, useId, useRef } from "react";

import { Icon } from "./Icon";

interface SliderProps {
  label: string;
  value: number;
  min: number;
  max: number;
  step: number;
  /** Shown as the value and read by screen readers. */
  format: (value: number) => string;
  /** Called continuously while moving (live preview). */
  onPreview: (value: number) => void;
  /** Called once when the gesture or key press ends (save). */
  onCommit: (value: number) => void;
  /** Double-click restores this value. */
  defaultValue?: number;
  orientation?: "horizontal" | "vertical";
  disabled?: boolean;
  /** Show the visible label above the slider. */
  showLabel?: boolean;
  /** Fill the range from this value instead of from `min` (pan: 0). */
  origin?: number;
  className?: string;
  style?: CSSProperties;
}

/**
 * A precise, keyboard-operable slider (arrows, Page Up/Down, Home/End). Previews while
 * moving and commits when the gesture ends, so audio follows without flooding saves.
 */
export function Slider({
  label,
  value,
  min,
  max,
  step,
  format,
  onPreview,
  onCommit,
  defaultValue,
  orientation = "horizontal",
  disabled,
  showLabel = false,
  origin,
  className,
  style,
}: SliderProps) {
  const id = useId();
  const clamped = Math.min(max, Math.max(min, value));
  const span = max - min || 1;
  const from = origin === undefined ? 0 : ((Math.min(origin, clamped) - min) / span) * 100;
  const to =
    origin === undefined
      ? ((clamped - min) / span) * 100
      : ((Math.max(origin, clamped) - min) / span) * 100;
  const last = useRef(clamped);

  return (
    <div
      className={`slider slider-${orientation}${className ? ` ${className}` : ""}`}
      style={style}
      data-disabled={disabled || undefined}
    >
      {showLabel && (
        <div className="slider-head">
          <span id={`${id}-label`} className="slider-label">
            {label}
          </span>
          <output className="slider-value tech" htmlFor={id}>
            {format(clamped)}
          </output>
        </div>
      )}
      <SliderPrimitive.Root
        className="slider-root"
        orientation={orientation}
        min={min}
        max={max}
        step={step}
        value={[clamped]}
        disabled={disabled}
        onValueChange={([next]) => {
          if (next === undefined) return;
          last.current = next;
          onPreview(next);
        }}
        onValueCommit={([next]) => onCommit(next ?? last.current)}
        onDoubleClick={() => {
          if (defaultValue === undefined || disabled) return;
          onPreview(defaultValue);
          onCommit(defaultValue);
        }}
      >
        <SliderPrimitive.Track className="slider-track">
          <span
            className="slider-range"
            style={
              orientation === "horizontal"
                ? { left: `${from}%`, right: `${100 - to}%` }
                : { bottom: `${from}%`, top: `${100 - to}%` }
            }
          />
        </SliderPrimitive.Track>
        <SliderPrimitive.Thumb
          id={id}
          className="slider-thumb"
          aria-label={showLabel ? undefined : label}
          aria-labelledby={showLabel ? `${id}-label` : undefined}
          aria-valuetext={format(clamped)}
        />
      </SliderPrimitive.Root>
      {!showLabel && <output className="slider-value tech">{format(clamped)}</output>}
    </div>
  );
}

export function Switch({
  checked,
  onCheckedChange,
  label,
  description,
  disabled,
}: {
  checked: boolean;
  onCheckedChange: (checked: boolean) => void;
  label: ReactNode;
  description?: ReactNode;
  disabled?: boolean;
}) {
  const id = useId();
  return (
    <div className="switch-field">
      <SwitchPrimitive.Root
        id={id}
        className="switch"
        checked={checked}
        onCheckedChange={onCheckedChange}
        disabled={disabled}
        aria-describedby={description ? `${id}-description` : undefined}
      >
        <SwitchPrimitive.Thumb className="switch-thumb" />
      </SwitchPrimitive.Root>
      <div className="switch-text">
        <label htmlFor={id}>{label}</label>
        {description && (
          <p id={`${id}-description`} className="field-hint">
            {description}
          </p>
        )}
      </div>
    </div>
  );
}

export function Checkbox({
  checked,
  onCheckedChange,
  label,
  disabled,
}: {
  checked: boolean;
  onCheckedChange: (checked: boolean) => void;
  label: ReactNode;
  disabled?: boolean;
}) {
  const id = useId();
  return (
    <div className="checkbox-field">
      <CheckboxPrimitive.Root
        id={id}
        className="checkbox"
        checked={checked}
        onCheckedChange={(next) => onCheckedChange(next === true)}
        disabled={disabled}
      >
        <CheckboxPrimitive.Indicator className="checkbox-indicator">
          <Icon name="check" size={13} animation="none" />
        </CheckboxPrimitive.Indicator>
      </CheckboxPrimitive.Root>
      <label htmlFor={id}>{label}</label>
    </div>
  );
}
