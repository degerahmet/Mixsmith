import { type InputHTMLAttributes, useRef } from "react";

import { Icon } from "./Icon";

/** A rounded search input with an icon and a clear button. */
export function SearchField({
  value,
  onValueChange,
  label,
  className,
  ...props
}: Omit<InputHTMLAttributes<HTMLInputElement>, "value" | "onChange"> & {
  value: string;
  onValueChange: (value: string) => void;
  /** Accessible name (the visible placeholder is not a label). */
  label: string;
}) {
  const input = useRef<HTMLInputElement | null>(null);
  return (
    <div className={className ? `search-field ${className}` : "search-field"}>
      <Icon name="search" size={16} className="search-field-icon" />
      <input
        ref={input}
        type="search"
        aria-label={label}
        value={value}
        onChange={(event) => onValueChange(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Escape" && value) {
            event.preventDefault();
            onValueChange("");
          }
        }}
        {...props}
      />
      {value && (
        <button
          type="button"
          className="search-field-clear"
          aria-label="Clear search"
          onClick={() => {
            onValueChange("");
            input.current?.focus();
          }}
        >
          <Icon name="x" size={14} />
        </button>
      )}
    </div>
  );
}
