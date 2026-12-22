import { ICONS, type IconAnimation, type IconName } from "../../design/icons";

export type { IconAnimation, IconName };

/**
 * Animated icons. Lucide shapes with a small, named motion that plays when the control
 * that holds the icon is hovered, focused, or pressed (see .icon rules in ui.css), or
 * continuously while `active` (playback, processing). Inspired by Animate UI's animated
 * Lucide icons, implemented with CSS transforms so idle icons cost nothing and
 * prefers-reduced-motion turns them off.
 */
interface IconProps {
  name: IconName;
  /** Pixels. 16 in dense controls, 18 by default, 20 to 24 for feature icons. */
  size?: number;
  /** Override the icon's default animation. */
  animation?: IconAnimation;
  /** Loop the animation while an operation runs (playback, processing). */
  active?: boolean;
  /** Accessible name. Without one the icon is decorative (aria-hidden). */
  label?: string;
  className?: string;
}

export function Icon({ name, size = 18, animation, active = false, label, className }: IconProps) {
  const [Component, defaultAnimation] = ICONS[name];
  return (
    <span
      className={className ? `icon ${className}` : "icon"}
      data-anim={animation ?? defaultAnimation}
      data-active={active || undefined}
      role={label ? "img" : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
      style={{ width: size, height: size }}
    >
      <Component size={size} strokeWidth={size <= 16 ? 2.1 : 1.9} absoluteStrokeWidth={false} />
    </span>
  );
}
