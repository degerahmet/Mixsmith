import { motion } from "motion/react";
import type { ReactNode } from "react";

import { fadeUp, inView, stagger } from "../../design/motion";

/** Fades content up as it scrolls into view (once). Use on content pages, not the studio. */
export function Reveal({
  children,
  className,
  delay = 0,
  as = "div",
}: {
  children: ReactNode;
  className?: string;
  delay?: number;
  as?: "div" | "section" | "li";
}) {
  const Component = motion[as];
  return (
    <Component
      className={className}
      variants={fadeUp}
      {...inView}
      transition={delay ? { delay } : undefined}
    >
      {children}
    </Component>
  );
}

/** Reveals its <StaggerItem> children one after another. */
export function Stagger({
  children,
  className,
  as = "div",
  each = 0.045,
}: {
  children: ReactNode;
  className?: string;
  as?: "div" | "ul" | "section";
  each?: number;
}) {
  const Component = motion[as];
  return (
    <Component className={className} variants={stagger(each)} initial="hidden" animate="visible">
      {children}
    </Component>
  );
}

export function StaggerItem({
  children,
  className,
  as = "div",
}: {
  children: ReactNode;
  className?: string;
  as?: "div" | "li";
}) {
  const Component = motion[as];
  return (
    <Component className={className} variants={fadeUp}>
      {children}
    </Component>
  );
}
