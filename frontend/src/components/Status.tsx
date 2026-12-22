import type { ReactNode } from "react";

import { AudioLines } from "./ui/Feedback";
import { Icon, type IconName } from "./ui/Icon";

/** An honest, indeterminate loading state (no fake percentages). */
export function Loading({ label = "Loading" }: { label?: string }) {
  return (
    <div className="status" role="status">
      <AudioLines size={22} />
      <span>{label}...</span>
    </div>
  );
}

export function ErrorMessage({ message, onRetry }: { message: string; onRetry?: () => unknown }) {
  return (
    <div className="status status-error" role="alert">
      <span className="status-icon">
        <Icon name="error" size={22} />
      </span>
      <p>{message}</p>
      {onRetry && (
        <button type="button" className="btn btn-secondary btn-sm" onClick={() => onRetry()}>
          <Icon name="refresh" size={15} />
          Try again
        </button>
      )}
    </div>
  );
}

export function EmptyState({
  title,
  children,
  icon,
}: {
  title: string;
  children?: ReactNode;
  icon?: IconName;
}) {
  return (
    <div className="status">
      {icon && (
        <span className="status-icon">
          <Icon name={icon} size={22} />
        </span>
      )}
      <p className="status-title">{title}</p>
      {children}
    </div>
  );
}
