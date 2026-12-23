import type { NamedSection } from "../../api/types";

/** The shortest section that editing can make. */
export const MIN_SECTION_SECONDS = 0.5;

const round = (seconds: number) => Math.round(seconds * 1000) / 1000;

/** `name`, or `name 2`, `name 3`, ... when another section has it: names are how a section is found. */
export function uniqueName(sections: NamedSection[], name: string, except = -1): string {
  const taken = new Set(
    sections.filter((_, i) => i !== except).map((section) => section.name.toLowerCase()),
  );
  if (!taken.has(name.toLowerCase())) return name;
  let count = 2;
  while (taken.has(`${name} ${count}`.toLowerCase())) count++;
  return `${name} ${count}`;
}

export function renameSection(sections: NamedSection[], index: number, name: string) {
  const unique = uniqueName(sections, name.trim(), index);
  return sections.map((section, i) => (i === index ? { ...section, name: unique } : section));
}

/** Move where a section starts. A section that touches it on the left ends there. */
export function moveStart(
  sections: NamedSection[],
  index: number,
  seconds: number,
): NamedSection[] {
  const section = sections[index];
  if (!section) return sections;
  const before = sections[index - 1];
  const lowest = before ? before.start_seconds + MIN_SECTION_SECONDS : 0;
  const start = round(
    Math.max(lowest, Math.min(section.end_seconds - MIN_SECTION_SECONDS, seconds)),
  );
  const touches = before !== undefined && before.end_seconds >= section.start_seconds - 0.001;
  return sections.map((item, i) => {
    if (i === index) return { ...item, start_seconds: start };
    if (i !== index - 1) return item;
    return { ...item, end_seconds: touches ? start : Math.min(item.end_seconds, start) };
  });
}

/** Whether `splitAt` would change anything at this time. */
export function canSplitAt(sections: NamedSection[], seconds: number): boolean {
  return sections.some(
    (section) =>
      seconds - section.start_seconds >= MIN_SECTION_SECONDS &&
      section.end_seconds - seconds >= MIN_SECTION_SECONDS,
  );
}

/** Cut the section at `seconds` in two. The second half gets the next free name. */
export function splitAt(sections: NamedSection[], seconds: number): NamedSection[] {
  if (!canSplitAt(sections, seconds)) return sections;
  const at = round(seconds);
  return sections.flatMap((section) =>
    section.start_seconds < at && at < section.end_seconds
      ? [
          { ...section, end_seconds: at },
          { ...section, name: uniqueName(sections, section.name), start_seconds: at },
        ]
      : [section],
  );
}

/** Join a section to the one before it, which keeps its name. */
export function joinToPrevious(sections: NamedSection[], index: number): NamedSection[] {
  const section = sections[index];
  if (!section || index === 0) return sections;
  return sections
    .map((item, i) => (i === index - 1 ? { ...item, end_seconds: section.end_seconds } : item))
    .filter((_, i) => i !== index);
}
