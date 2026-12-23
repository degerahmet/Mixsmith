/**
 * Track colors. Every track gets a color key, either chosen by the user (kept in
 * localStorage, on this machine only) or derived from its instrument category. Components
 * apply it with `trackStyle(key)`, which sets --track, --track-soft, and --track-ink.
 *
 * Color is never the only signal: pair it with the track name and `CATEGORY_LABELS` /
 * the category icon.
 */
import type { CSSProperties } from "react";
import { useSyncExternalStore } from "react";

import type { IconName } from "./icons";

export const TRACK_COLORS = [
  "lavender",
  "peach",
  "mint",
  "sky",
  "rose",
  "lemon",
  "aqua",
  "coral",
] as const;
export type TrackColor = (typeof TRACK_COLORS)[number];

export const COLOR_LABELS: Record<TrackColor, string> = {
  mint: "Mint",
  lavender: "Lavender",
  peach: "Peach",
  sky: "Sky",
  rose: "Rose",
  lemon: "Lemon",
  aqua: "Aqua",
  coral: "Coral",
};

export const CATEGORIES = [
  "vocals",
  "drums",
  "bass",
  "guitar",
  "synth",
  "piano",
  "percussion",
  "other",
] as const;
export type Category = (typeof CATEGORIES)[number];

export const CATEGORY_COLORS: Record<Category, TrackColor> = {
  vocals: "lavender",
  drums: "peach",
  bass: "mint",
  guitar: "sky",
  synth: "rose",
  piano: "lemon",
  percussion: "aqua",
  other: "coral",
};

export const CATEGORY_LABELS: Record<Category, string> = {
  vocals: "Vocals",
  drums: "Drums",
  bass: "Bass",
  guitar: "Guitar",
  synth: "Synth",
  piano: "Piano and keys",
  percussion: "Percussion",
  other: "Other",
};

/** Icon shown next to a track color, so the category never relies on color alone. */
export const CATEGORY_ICONS: Record<Category, IconName> = {
  vocals: "mic",
  drums: "drum",
  bass: "waves",
  guitar: "guitar",
  synth: "sparkles",
  piano: "piano",
  percussion: "activity",
  other: "music",
};

// Checked in order, so "bass drum" counts as drums before "bass" counts as bass.
const CATEGORY_WORDS: [Category, RegExp][] = [
  ["percussion", /\b(perc|percussion|shaker|tamb|tambourine|conga|bongo|clap|cowbell)/],
  ["drums", /\b(drum|drums|kick|snare|hat|hihat|hi-hat|tom|toms|cymbal|overhead|oh|room|bd|sd)\b/],
  ["vocals", /\b(vox|vocal|vocals|voice|lead ?vox|bv|bvs|backing|choir|adlib|harmony|sing)/],
  ["bass", /\b(bass|sub|808)\b/],
  ["guitar", /\b(gtr|guitar|guitars|acoustic|electric)/],
  ["piano", /\b(piano|keys|rhodes|wurli|organ|epiano|ep)\b/],
  ["synth", /\b(synth|pad|lead|arp|pluck|saw|moog|strings?)\b/],
];

/** Instrument category from the track role, or failing that, from its name. */
export function categoryFor(track: { name: string; role: string | null }): Category {
  const role = track.role?.toLowerCase().trim();
  if (role && (CATEGORIES as readonly string[]).includes(role)) return role as Category;
  // What is left without the vocals keeps the vocal track's name, so do not guess from it.
  if (role === "instrumental") return "other";
  const text = `${role ?? ""} ${track.name}`.toLowerCase().replace(/[_.-]+/g, " ");
  for (const [category, pattern] of CATEGORY_WORDS) {
    if (pattern.test(text)) return category;
  }
  return "other";
}

/** CSS custom properties that color a component for one track. */
export function trackStyle(color: TrackColor): CSSProperties {
  return {
    "--track": `var(--track-${color})`,
    "--track-soft": `var(--track-${color}-soft)`,
    "--track-ink": `var(--track-${color}-ink)`,
  } as CSSProperties;
}

/** A stable color for anything without a category (projects, generic items). */
export function colorFromId(id: string | number): TrackColor {
  const text = String(id);
  let hash = 0;
  for (let i = 0; i < text.length; i++) hash = (hash * 31 + text.charCodeAt(i)) >>> 0;
  return TRACK_COLORS[hash % TRACK_COLORS.length]!;
}

// User-chosen colors, per project and track, on this machine only.

const STORAGE_KEY = "mixsmith.trackColors";
type Overrides = Record<string, TrackColor>;
const listeners = new Set<() => void>();
let overrides: Overrides = readOverrides();

function readOverrides(): Overrides {
  try {
    const stored = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "{}") as Record<string, unknown>;
    const valid: Overrides = {};
    for (const [key, value] of Object.entries(stored)) {
      if ((TRACK_COLORS as readonly unknown[]).includes(value)) valid[key] = value as TrackColor;
    }
    return valid;
  } catch {
    return {};
  }
}

const overrideKey = (projectId: string, trackId: number) => `${projectId}:${trackId}`;

/** Set (or with `null`, clear) the user's color for a track. */
export function setTrackColor(projectId: string, trackId: number, color: TrackColor | null) {
  const next = { ...overrides };
  if (color === null) delete next[overrideKey(projectId, trackId)];
  else next[overrideKey(projectId, trackId)] = color;
  overrides = next;
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
  } catch {
    // Storage can be full or blocked; the color still applies until reload.
  }
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

// User-chosen emoji, per project and track, on this machine only. Decorative: the track
// name always stays next to it as text or an accessible name.

const EMOJI_KEY = "mixsmith.trackEmoji";
type EmojiOverrides = Record<string, string>;
let emojiOverrides: EmojiOverrides = readEmojiOverrides();

/** Curated music emoji offered by the picker. Any single emoji is accepted too. */
export const TRACK_EMOJI = [
  "🎤",
  "🎙️",
  "🥁",
  "🪘",
  "🎸",
  "🪕",
  "🎹",
  "🎻",
  "🎺",
  "🎷",
  "🪗",
  "🪈",
  "🔊",
  "🎧",
  "🎛️",
  "🎚️",
  "🎵",
  "🎶",
  "✨",
  "🔥",
  "💫",
  "🌊",
  "⚡",
  "💥",
  "🌙",
  "☀️",
  "❤️",
  "💎",
  "🚀",
  "👻",
  "🤖",
  "🎼",
] as const;

/** True when `text` is exactly one grapheme that contains an emoji. */
export function isSingleEmoji(text: string): boolean {
  const value = text.trim();
  if (!value || value.length > 32) return false;
  const segmenter = new Intl.Segmenter(undefined, { granularity: "grapheme" });
  if (Array.from(segmenter.segment(value)).length !== 1) return false;
  return /\p{Extended_Pictographic}|\p{Regional_Indicator}/u.test(value);
}

function readEmojiOverrides(): EmojiOverrides {
  try {
    const stored = JSON.parse(localStorage.getItem(EMOJI_KEY) ?? "{}") as Record<string, unknown>;
    const valid: EmojiOverrides = {};
    for (const [key, value] of Object.entries(stored)) {
      if (typeof value === "string" && isSingleEmoji(value)) valid[key] = value;
    }
    return valid;
  } catch {
    return {};
  }
}

/** Set (or with `null`, clear) the user's emoji for a track. Invalid values are ignored. */
export function setTrackEmoji(projectId: string, trackId: number, emoji: string | null) {
  const key = overrideKey(projectId, trackId);
  const next = { ...emojiOverrides };
  if (emoji === null) delete next[key];
  else if (isSingleEmoji(emoji)) next[key] = emoji.trim();
  else return;
  emojiOverrides = next;
  try {
    localStorage.setItem(EMOJI_KEY, JSON.stringify(next));
  } catch {
    // Storage can be full or blocked; the emoji still applies until reload.
  }
  for (const listener of listeners) listener();
}

export interface TrackColorInfo {
  color: TrackColor;
  category: Category;
  /** True when the user picked the color instead of the category default. */
  custom: boolean;
  /** The user's emoji for this track, shown in place of the category icon (decorative). */
  emoji?: string;
}

/** Look up colors for any track of a project; re-renders when the user changes one. */
export function useTrackColors(projectId: string) {
  const current = useSyncExternalStore(subscribe, () => overrides);
  const emojis = useSyncExternalStore(subscribe, () => emojiOverrides);
  return (track: { id: number; name: string; role: string | null }): TrackColorInfo => {
    const category = categoryFor(track);
    const key = overrideKey(projectId, track.id);
    const custom = current[key];
    const emoji = emojis[key];
    const info: TrackColorInfo = {
      color: custom ?? CATEGORY_COLORS[category],
      category,
      custom: custom !== undefined,
    };
    if (emoji !== undefined) info.emoji = emoji;
    return info;
  };
}
