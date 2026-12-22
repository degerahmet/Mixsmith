/**
 * Tabs and segmented controls with a shared-layout selection pill that glides between
 * options (Motion layoutId). Radix provides roles, roving focus, and arrow keys.
 */
import { motion } from "motion/react";
import { Tabs as TabsPrimitive, ToggleGroup } from "radix-ui";
import { type ReactNode, useId } from "react";

import { spring } from "../../design/motion";
import { Icon, type IconName } from "./Icon";

export interface TabItem<T extends string> {
  value: T;
  label: ReactNode;
  icon?: IconName;
  disabled?: boolean;
}

interface TabsProps<T extends string> {
  value: T;
  onValueChange: (value: T) => void;
  items: TabItem<T>[];
  /** Accessible name of the tab list. */
  label: string;
  size?: "sm" | "md";
  children?: ReactNode;
  className?: string;
}

/** Tab list plus panels: put <TabPanel value="..."> elements in `children`. */
export function Tabs<T extends string>({
  value,
  onValueChange,
  items,
  label,
  size = "md",
  children,
  className,
}: TabsProps<T>) {
  const layoutId = useId();
  return (
    <TabsPrimitive.Root
      value={value}
      onValueChange={(next) => onValueChange(next as T)}
      className={className}
    >
      <TabsPrimitive.List className={`segmented segmented-${size}`} aria-label={label}>
        {items.map((item) => (
          <TabsPrimitive.Trigger
            key={item.value}
            value={item.value}
            disabled={item.disabled}
            className="segmented-item"
          >
            {item.value === value && (
              <motion.span
                layoutId={layoutId}
                className="segmented-pill"
                transition={spring.layout}
                aria-hidden="true"
              />
            )}
            <span className="segmented-content">
              {item.icon && <Icon name={item.icon} size={size === "sm" ? 14 : 16} />}
              {item.label}
            </span>
          </TabsPrimitive.Trigger>
        ))}
      </TabsPrimitive.List>
      {children}
    </TabsPrimitive.Root>
  );
}

export function TabPanel({
  value,
  children,
  className,
}: {
  value: string;
  children: ReactNode;
  className?: string;
}) {
  return (
    <TabsPrimitive.Content value={value} className={className}>
      {children}
    </TabsPrimitive.Content>
  );
}

interface SegmentedProps<T extends string> {
  value: T;
  onValueChange: (value: T) => void;
  items: TabItem<T>[];
  label: string;
  size?: "sm" | "md";
  /** Show only icons; item labels become accessible names and tooltips. */
  iconOnly?: boolean;
}

/** A single choice among a few options (view mode, theme). Not tied to panels. */
export function SegmentedControl<T extends string>({
  value,
  onValueChange,
  items,
  label,
  size = "md",
  iconOnly = false,
}: SegmentedProps<T>) {
  const layoutId = useId();
  return (
    <ToggleGroup.Root
      type="single"
      value={value}
      onValueChange={(next) => next && onValueChange(next as T)}
      aria-label={label}
      className={`segmented segmented-${size}`}
    >
      {items.map((item) => (
        <ToggleGroup.Item
          key={item.value}
          value={item.value}
          disabled={item.disabled}
          className={`segmented-item${iconOnly ? " segmented-item-icon" : ""}`}
          aria-label={iconOnly && typeof item.label === "string" ? item.label : undefined}
          title={iconOnly && typeof item.label === "string" ? item.label : undefined}
        >
          {item.value === value && (
            <motion.span
              layoutId={layoutId}
              className="segmented-pill"
              transition={spring.layout}
              aria-hidden="true"
            />
          )}
          <span className="segmented-content">
            {item.icon && <Icon name={item.icon} size={size === "sm" ? 14 : 16} />}
            {!iconOnly && item.label}
          </span>
        </ToggleGroup.Item>
      ))}
    </ToggleGroup.Root>
  );
}
