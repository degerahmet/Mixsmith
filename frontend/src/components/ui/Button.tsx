import { type ButtonHTMLAttributes, forwardRef, type ReactNode } from "react";
import { Link, type LinkProps } from "react-router";

import { Icon, type IconName } from "./Icon";
import { Tooltip } from "./Tooltip";

export type ButtonVariant = "primary" | "secondary" | "soft" | "ghost" | "danger" | "ghost-danger";
export type ButtonSize = "sm" | "md" | "lg";

interface CommonProps {
  variant?: ButtonVariant;
  size?: ButtonSize;
  /** Icon before the label. */
  icon?: IconName;
  /** Icon after the label. */
  iconEnd?: IconName;
  /** Shows a spinner and disables the button; keep the label meaningful ("Saving..."). */
  loading?: boolean;
  /** Stretch to the container width. */
  block?: boolean;
}

function classes({ variant = "secondary", size = "md", block }: CommonProps, extra?: string) {
  return ["btn", `btn-${variant}`, `btn-${size}`, block && "btn-block", extra]
    .filter(Boolean)
    .join(" ");
}

function Content({
  icon,
  iconEnd,
  loading,
  size,
  children,
}: CommonProps & { children: ReactNode }) {
  const iconSize = size === "sm" ? 15 : size === "lg" ? 19 : 17;
  return (
    <>
      {loading ? (
        <span className="btn-spinner" aria-hidden="true" />
      ) : (
        icon && <Icon name={icon} size={iconSize} />
      )}
      {children !== undefined && children !== null && <span className="btn-label">{children}</span>}
      {iconEnd && <Icon name={iconEnd} size={iconSize} />}
    </>
  );
}

export type ButtonProps = CommonProps & ButtonHTMLAttributes<HTMLButtonElement>;

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { variant, size, icon, iconEnd, loading, block, className, children, disabled, type, ...props },
  ref,
) {
  return (
    <button
      ref={ref}
      type={type ?? "button"}
      className={classes({ variant, size, block }, className)}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      {...props}
    >
      <Content icon={icon} iconEnd={iconEnd} loading={loading} size={size}>
        {children}
      </Content>
    </button>
  );
});

export function ButtonLink({
  variant,
  size,
  icon,
  iconEnd,
  block,
  className,
  children,
  ...props
}: CommonProps & LinkProps) {
  return (
    <Link className={classes({ variant, size, block }, className)} {...props}>
      <Content icon={icon} iconEnd={iconEnd} size={size}>
        {children}
      </Content>
    </Link>
  );
}

export type IconButtonProps = Omit<ButtonProps, "icon" | "iconEnd" | "children"> & {
  icon: IconName;
  /** Accessible name, also shown as a tooltip. */
  label: string;
  /** Hide the tooltip (for example when a visible label sits next to the button). */
  noTooltip?: boolean;
  /** Animate the icon continuously (an operation is running). */
  active?: boolean;
};

/** A square button with only an icon. `label` is required: it names the button. */
export const IconButton = forwardRef<HTMLButtonElement, IconButtonProps>(function IconButton(
  { icon, label, noTooltip, active, variant = "ghost", size = "md", className, ...props },
  ref,
) {
  const iconSize = size === "sm" ? 15 : size === "lg" ? 20 : 17;
  const button = (
    <button
      ref={ref}
      type="button"
      aria-label={label}
      className={classes({ variant, size }, `btn-icon ${className ?? ""}`.trim())}
      {...props}
    >
      <Icon name={icon} size={iconSize} active={active} />
    </button>
  );
  return noTooltip ? button : <Tooltip content={label}>{button}</Tooltip>;
});
