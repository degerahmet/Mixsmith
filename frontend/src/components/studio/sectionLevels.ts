import type { LevelChange, NamedSection } from "../../api/types";

/** The backend's default, long enough not to click and short enough to sound like a step. */
export const DEFAULT_FADE_SECONDS = 0.05;
/** The shortest level change the backend accepts. */
const MIN_SECONDS = 0.05;

const near = (a: number, b: number) => Math.abs(a - b) < 0.005;

export function matches(change: LevelChange, section: NamedSection): boolean {
  return (
    near(change.start_seconds, section.start_seconds) &&
    near(change.end_seconds, section.end_seconds)
  );
}

export function sectionLevel(automation: LevelChange[], section: NamedSection): number {
  return automation.find((change) => matches(change, section))?.gain_db ?? 0;
}

/** Put `next` in place of whatever was there. 0 dB clears that stretch. */
export function withSectionLevel(automation: LevelChange[], next: LevelChange): LevelChange[] {
  const rest = automation.flatMap((old) =>
    [
      { ...old, end_seconds: Math.min(old.end_seconds, next.start_seconds) },
      { ...old, start_seconds: Math.max(old.start_seconds, next.end_seconds) },
    ].filter((part) => part.end_seconds - part.start_seconds >= MIN_SECONDS),
  );
  return [...rest, ...(next.gain_db === 0 ? [] : [next])].sort(
    (a, b) => a.start_seconds - b.start_seconds,
  );
}
