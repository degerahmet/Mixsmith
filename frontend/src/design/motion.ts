/**
 * Shared motion tokens and presets for Motion for React. The durations mirror the CSS
 * custom properties in styles/tokens.css (--dur-*), so CSS and JS animations feel alike.
 *
 * Rules: animations never block input, never move audio content away from its real
 * timeline position, and <MotionConfig reducedMotion="user"> (main.tsx) turns transform
 * and layout animations off when the system asks for reduced motion.
 */
import type { Transition, Variants } from "motion/react";

/** Seconds. */
export const duration = {
  micro: 0.14,
  standard: 0.22,
  layout: 0.32,
  page: 0.36,
} as const;

export const ease = {
  out: [0.22, 1, 0.36, 1],
  inOut: [0.65, 0, 0.35, 1],
} as const;

export const spring = {
  /** Buttons, toggles, selection pills: quick with a hint of bounce. */
  snappy: { type: "spring", stiffness: 520, damping: 34, mass: 0.7 },
  /** Panels, cards, dialogs: soft and settled. */
  soft: { type: "spring", stiffness: 260, damping: 30, mass: 0.9 },
  /** Shared layout animations (tab indicators, reordering). */
  layout: { type: "spring", stiffness: 420, damping: 38, mass: 0.8 },
} as const satisfies Record<string, Transition>;

export const transition = {
  micro: { duration: duration.micro, ease: ease.out },
  standard: { duration: duration.standard, ease: ease.out },
  layout: { duration: duration.layout, ease: ease.out },
  page: { duration: duration.page, ease: ease.out },
} as const satisfies Record<string, Transition>;

export const fade: Variants = {
  hidden: { opacity: 0 },
  visible: { opacity: 1, transition: transition.standard },
  exit: { opacity: 0, transition: transition.micro },
};

export const fadeUp: Variants = {
  hidden: { opacity: 0, y: 12 },
  visible: { opacity: 1, y: 0, transition: transition.layout },
  exit: { opacity: 0, y: 6, transition: transition.micro },
};

export const scaleIn: Variants = {
  hidden: { opacity: 0, scale: 0.96 },
  visible: { opacity: 1, scale: 1, transition: spring.soft },
  exit: { opacity: 0, scale: 0.98, transition: transition.micro },
};

/** Parent for staggered reveals; children use `fadeUp` (or any variant with the same keys). */
export function stagger(each = 0.045, delayChildren = 0): Variants {
  return {
    hidden: {},
    visible: { transition: { staggerChildren: each, delayChildren } },
  };
}

/** Enter-only page transition: the new page never waits for the old one to leave. */
export const page: Variants = {
  hidden: { opacity: 0, y: 10 },
  visible: { opacity: 1, y: 0, transition: transition.page },
};

/** Collapsible content (height auto). */
export const collapse: Variants = {
  collapsed: { height: 0, opacity: 0, transition: transition.standard },
  expanded: { height: "auto", opacity: 1, transition: transition.layout },
};

export const overlay: Variants = {
  hidden: { opacity: 0 },
  visible: { opacity: 1, transition: transition.standard },
  exit: { opacity: 0, transition: transition.micro },
};

export const dialog: Variants = {
  hidden: { opacity: 0, scale: 0.96, y: 12 },
  visible: { opacity: 1, scale: 1, y: 0, transition: spring.soft },
  exit: { opacity: 0, scale: 0.98, y: 6, transition: transition.micro },
};

export const toast: Variants = {
  hidden: { opacity: 0, y: 16, scale: 0.96 },
  visible: { opacity: 1, y: 0, scale: 1, transition: spring.snappy },
  exit: { opacity: 0, x: 24, transition: transition.micro },
};

/** Gentle lift for cards on hover; pair with whileHover="hover" and whileTap="tap". */
export const lift: Variants = {
  rest: { y: 0 },
  hover: { y: -3, transition: spring.snappy },
  tap: { y: 0, scale: 0.99, transition: spring.snappy },
};

/** Props for a scroll-driven reveal (see components/ui/Reveal). */
export const inView = {
  initial: "hidden",
  whileInView: "visible",
  viewport: { once: true, margin: "0px 0px -8% 0px" },
} as const;
