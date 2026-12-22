/** Progress, skeletons, and the music-flavoured activity indicator. */
import type { CSSProperties } from "react";

interface ProgressProps {
  /** 0 to 1. Leave out when progress cannot be measured: the bar shows an honest
   * indeterminate state instead of a made-up percentage. */
  value?: number;
  label: string;
  size?: "sm" | "md";
  showValue?: boolean;
}

export function Progress({ value, label, size = "md", showValue = false }: ProgressProps) {
  const known = value !== undefined && Number.isFinite(value);
  const percent = known ? Math.round(Math.min(1, Math.max(0, value)) * 100) : undefined;
  return (
    <div className={`progress progress-${size}`}>
      <div
        className="progress-track"
        role="progressbar"
        aria-label={label}
        aria-valuemin={known ? 0 : undefined}
        aria-valuemax={known ? 100 : undefined}
        aria-valuenow={percent}
        aria-valuetext={known ? `${percent}%` : "In progress"}
        data-indeterminate={!known || undefined}
      >
        <span className="progress-bar" style={known ? { width: `${percent}%` } : undefined} />
      </div>
      {showValue && known && <span className="progress-value tech">{percent}%</span>}
    </div>
  );
}

export function Skeleton({
  width,
  height = "1rem",
  radius,
  className,
}: {
  width?: CSSProperties["width"];
  height?: CSSProperties["height"];
  radius?: CSSProperties["borderRadius"];
  className?: string;
}) {
  return (
    <span
      className={className ? `skeleton ${className}` : "skeleton"}
      style={{ width, height, borderRadius: radius }}
      aria-hidden="true"
    />
  );
}

/**
 * Animated audio lines: an indeterminate "working" indicator (loading, processing,
 * rendering). It only moves while `active`; it never stands for a real level meter.
 */
export function AudioLines({
  active = true,
  size = 20,
  label,
}: {
  active?: boolean;
  size?: number;
  /** Accessible name; leave out when a visible label sits next to it. */
  label?: string;
}) {
  return (
    <span
      className="audio-lines"
      data-active={active || undefined}
      style={{ height: size, width: size * 1.1 }}
      role={label ? "img" : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
    >
      {[0, 1, 2, 3, 4].map((index) => (
        <span key={index} style={{ animationDelay: `${index * -0.18}s` }} />
      ))}
    </span>
  );
}
