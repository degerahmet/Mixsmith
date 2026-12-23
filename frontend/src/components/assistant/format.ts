/**
 * Pure helpers for the assistant UI: readable tool-call summaries, the text context that
 * references add to a message, render ids found in tool calls, and track mentions.
 */
import { formatDb, formatPan, formatTime } from "../../audio/format";
import type { AssistantAttachment } from "../../hooks/useAssistant";
import type {
  ProviderId,
  Render,
  RunState,
  TokenUsage,
  Track,
  ToolCallRecord,
} from "../../api/types";
import type { IconName } from "../ui/Icon";

export const PROVIDER_NAMES: Record<ProviderId, string> = {
  codex: "Codex CLI",
  ollama: "Ollama",
};

/** "Preview · 14:02" */
export function renderLabel(render: Render): string {
  const time = new Date(render.created_at).toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
  });
  return `${render.kind === "export" ? "Export" : "Preview"} · ${time}`;
}

// Run states

const STATE_LABELS: Record<RunState, string> = {
  preparing_context: "Reading the project...",
  analyzing: "Measuring the audio...",
  planning: "Thinking...",
  executing_tool: "Changing the mix...",
  rendering: "Rendering a preview...",
  evaluating: "Comparing before and after...",
  awaiting_review: "Ready for you to listen",
  completed: "Done",
  cancelled: "Stopped",
  failed: "Failed",
};

/** What the assistant is doing now. Renders report elapsed time, not a percentage. */
export function stateLabel(state: RunState, renderSeconds: number | null = null): string {
  const label = STATE_LABELS[state];
  return state === "rendering" && renderSeconds !== null && renderSeconds >= 2
    ? `${label} ${Math.round(renderSeconds)} s`
    : label;
}

// Tokens

/** Adds up what was reported. A count nobody reported stays null. */
export function sumUsage(items: (TokenUsage | null)[]): TokenUsage {
  const sum = (key: keyof TokenUsage) => {
    const known = items.map((item) => item?.[key] ?? null).filter((n) => n !== null);
    return known.length > 0 ? known.reduce((a, b) => a + b, 0) : null;
  };
  return { input_tokens: sum("input_tokens"), output_tokens: sum("output_tokens") };
}

/** "1,240 tokens (1,200 in, 40 out)", or null when nothing was reported. */
export function usageLabel(usage: TokenUsage | null): string | null {
  const input = usage?.input_tokens ?? null;
  const output = usage?.output_tokens ?? null;
  const n = (value: number) => value.toLocaleString("en-US");
  if (input !== null && output !== null) {
    return `${n(input + output)} tokens (${n(input)} in, ${n(output)} out)`;
  }
  if (input !== null) return `${n(input)} input tokens`;
  return output !== null ? `${n(output)} output tokens` : null;
}

// Tool calls

export interface ToolView {
  title: string;
  icon: IconName;
  /** The track the call targets, when it names one. */
  trackIds: number[];
  /** True when the call edits a master bus. */
  master: boolean;
  /** Readable argument rows for the expanded card. */
  details: { label: string; value: string }[];
}

/** Tool name without an MCP server prefix ("mixsmith.set_track_gain" -> "set_track_gain"). */
export function toolBaseName(name: string): string {
  const parts = name.split(/\.|__/);
  return parts[parts.length - 1] ?? name;
}

function num(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function humanize(key: string): string {
  const text = key
    .replace(/_db$/, " (dB)")
    .replace(/_hz$/, " (Hz)")
    .replace(/_ms$/, " (ms)")
    .replace(/_seconds$/, " (s)")
    .replace(/_/g, " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

function readable(value: unknown): string {
  if (value === null || value === undefined) return "none";
  if (typeof value === "boolean") return value ? "yes" : "no";
  if (typeof value === "number") return Number.isInteger(value) ? String(value) : value.toFixed(2);
  if (typeof value === "string") return value;
  if (Array.isArray(value)) return `${value.length} item${value.length === 1 ? "" : "s"}`;
  if (isRecord(value)) {
    return Object.entries(value)
      .map(([k, v]) => `${humanize(k).toLowerCase()} ${readable(v)}`)
      .join(", ");
  }
  return String(value);
}

/** Track ids a call targets: track_id, track_ids, and the track sources of a comparison. */
export function targetTrackIds(args: Record<string, unknown>): number[] {
  const ids = new Set<number>();
  const add = (value: unknown) => {
    const id = num(value);
    if (id !== null) ids.add(id);
  };
  add(args.track_id);
  if (Array.isArray(args.track_ids)) args.track_ids.forEach(add);
  for (const key of ["a", "b", "source"]) {
    const source = args[key];
    if (isRecord(source) && source.kind === "track") add(source.track_id);
  }
  return [...ids];
}

function sourceName(source: unknown, trackName: (id: number) => string): string {
  if (!isRecord(source)) return "a version";
  switch (source.kind) {
    case "render":
      return "a render";
    case "track": {
      const id = num(source.track_id);
      return id === null ? "a track" : trackName(id);
    }
    case "reference":
      return typeof source.file_name === "string" ? source.file_name : "a reference";
    case "mix":
      return "the live mix";
    default:
      return "a version";
  }
}

const HIDDEN_ARGS = new Set(["project_id", "expected_revision"]);

const EFFECT_TOOLS = new Set(["update_effect", "remove_effect"]);

export function describeTool(call: ToolCallRecord, tracks: Track[]): ToolView {
  const args = call.arguments;
  const name = toolBaseName(call.name);
  const trackName = (id: number) => tracks.find((t) => t.id === id)?.name ?? `track ${id}`;
  const trackIds = targetTrackIds(args);
  // Effect tools without a track work on the master bus.
  const master =
    args.track_id === undefined && (name.startsWith("apply_") || EFFECT_TOOLS.has(name));
  const details = Object.entries(args)
    .filter(([key]) => !HIDDEN_ARGS.has(key))
    .map(([key, value]) => ({
      label: humanize(key),
      value:
        key === "track_id" && num(value) !== null
          ? `${trackName(value as number)} (id ${String(value)})`
          : readable(value),
    }));
  const view = (title: string, icon: IconName): ToolView => ({
    title,
    icon,
    trackIds,
    master,
    details,
  });
  const where = args.bus_id ? " on a bus" : master ? " on the master bus" : "";

  switch (name) {
    case "list_projects":
      return view("Looked up the project", "folder");
    case "get_session":
      return view("Read the session", "layers");
    case "list_tracks":
      return view("Listed the tracks", "list");
    case "analyze_track":
      return view("Analyzed a track", "activity");
    case "analyze_mix":
      return view("Analyzed the mix", "activity");
    case "analyze_structure":
      return view("Estimated tempo, key, and sections", "music");
    case "analyze_reference":
      return view(
        `Analyzed reference ${typeof args.file_name === "string" ? args.file_name : ""}`.trim(),
        "headphones",
      );
    case "detect_frequency_masking":
      return view("Checked frequency masking", "waves");
    case "set_track_gain": {
      const gain = num(args.gain_db);
      return view(gain === null ? "Changed gain" : `Set gain to ${formatDb(gain)}`, "sliders");
    }
    case "set_track_pan": {
      const pan = num(args.pan);
      return view(pan === null ? "Changed pan" : `Panned to ${formatPan(pan)}`, "sliders");
    }
    case "set_section_level": {
      const gain = num(args.gain_db);
      const place =
        typeof args.section === "string"
          ? args.section
          : `${formatTime(num(args.start_seconds) ?? 0)} to ${formatTime(num(args.end_seconds) ?? 0)}`;
      return view(
        gain === null ? "Changed a section's level" : `Set ${place} to ${formatDb(gain)}`,
        "sliders",
      );
    }
    case "set_track_mute":
      return args.mute ? view("Muted", "volume-off") : view("Unmuted", "volume");
    case "set_track_solo":
      return view(args.solo ? "Soloed" : "Unsoloed", "headphones");
    case "apply_eq":
      return view(`Added EQ${where}`, "sliders");
    case "apply_compression":
      return view(`Added compression${where}`, "gauge");
    case "apply_limiter":
      return view(`Added a limiter${where}`, "gauge");
    case "apply_reverb":
      return view(`Added reverb${where}`, "sparkles");
    case "apply_highpass":
      return view(`Added a high-pass filter${where}`, "sliders");
    case "apply_lowpass":
      return view(`Added a low-pass filter${where}`, "sliders");
    case "apply_saturation":
      return view(`Added saturation${where}`, "waves");
    case "apply_stereo_width":
      return view(`Changed the stereo width${where}`, "maximize");
    case "apply_deesser":
      return view(`Added a de-esser${where}`, "mic");
    case "apply_gate":
      return view(`Added a gate${where}`, "gauge");
    case "apply_delay":
      return view(`Added a delay${where}`, "repeat");
    case "apply_multiband":
      return view(`Added multiband compression${where}`, "gauge");
    case "apply_sidechain":
      return view("Added a sidechain", "waves");
    case "apply_chorus":
      return view(`Added a chorus${where}`, "layers");
    case "create_bus":
      return view(`Added the bus ${String(args.name ?? "")}`.trim(), "layers");
    case "update_bus":
      return view("Adjusted a bus", "layers");
    case "remove_bus":
      return view("Removed a bus", "layers");
    case "set_track_output":
      return view(`Changed the output`, "layers");
    case "set_track_send":
      return view(`${args.remove === true ? "Removed a send" : "Set a send"}`, "layers");
    case "get_track_details":
      return view("Read a track's settings", "layers");
    case "update_effect": {
      const index = num(args.index);
      const changes = isRecord(args.changes) ? readable(args.changes) : "";
      const slot = index === null ? "an effect" : `effect ${index + 1}`;
      return view(`Tweaked ${slot}${where}${changes ? `: ${changes}` : ""}`, "sliders");
    }
    case "remove_effect": {
      const index = num(args.index);
      return view(
        `Removed ${index === null ? "an effect" : `effect ${index + 1}`}${where}`,
        "trash",
      );
    }
    case "render_preview": {
      const seconds = num(args.duration_seconds) ?? 30;
      return view(`Rendered a ${Math.round(seconds)} s preview`, "disc");
    }
    case "get_render":
      return view("Checked a render", "disc");
    case "compare_audio_versions":
      return view(
        `Compared ${sourceName(args.a, trackName)} with ${sourceName(args.b, trackName)}`,
        "layers",
      );
    case "get_mastering_metrics":
      return view(`Checked mastering of ${sourceName(args.source, trackName)}`, "gauge");
    case "export_audio":
      return view("Exported the mix", "download");
    case "shell":
      return view("Ran a shell command", "alert");
    default:
      return view(humanize(name), "settings");
  }
}

// Render ids

const UUID = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/g;

/**
 * Ids that may name renders: render_id arguments, render sources of comparisons, and
 * UUIDs in the result summary. Callers must check them against the project's real
 * renders (a summary also holds the project id).
 */
export function candidateRenderIds(call: ToolCallRecord): string[] {
  if (call.ok === false) return [];
  const ids = new Set<string>();
  const args = call.arguments;
  if (typeof args.render_id === "string") ids.add(args.render_id);
  for (const key of ["a", "b", "source"]) {
    const source = args[key];
    if (isRecord(source) && source.kind === "render" && typeof source.render_id === "string") {
      ids.add(source.render_id);
    }
  }
  for (const match of call.summary?.match(UUID) ?? []) ids.add(match);
  return [...ids];
}

// References as text context

const CONTEXT_LINE = /^\[(Tracks|Renders): (.*)\]$/;

/**
 * The text added after a message so the assistant knows which renders the user means.
 * Tracks are sent as ids next to the message (older messages carry them as text).
 */
export function contextLines(attachments: AssistantAttachment[]): string {
  const renders = attachments.filter((a) => a.kind === "render");
  const lines: string[] = [];
  if (renders.length > 0) {
    lines.push(`[Renders: ${renders.map((r) => `${r.name} (id ${r.id})`).join(", ")}]`);
  }
  return lines.join("\n");
}

export interface ParsedContext {
  attachments: AssistantAttachment[];
  text: string;
}

/**
 * Split a sent message back into the text the user wrote and its reference chips. The
 * context lines come last, so the conversation title (its first line) stays the user's.
 */
export function parseContext(content: string): ParsedContext {
  const lines = content.split("\n");
  const attachments: AssistantAttachment[] = [];
  let index = lines.length;
  while (index > 0) {
    const match = CONTEXT_LINE.exec((lines[index - 1] ?? "").trim());
    if (!match) break;
    index--;
    const [, kind, list = ""] = match;
    for (const part of list.split(/,\s*(?![^()]*\))/)) {
      const item = /^(.*) \(id ([^)]+)\)$/.exec(part.trim());
      if (!item) continue;
      const [, itemName = "", id = ""] = item;
      if (kind === "Tracks" && Number.isFinite(Number(id))) {
        attachments.unshift({ kind: "track", id: Number(id), name: itemName });
      } else if (kind === "Renders") {
        attachments.unshift({ kind: "render", id, name: itemName });
      }
    }
  }
  if (attachments.length === 0) return { attachments, text: content };
  return { attachments, text: lines.slice(0, index).join("\n").trim() };
}

// Track mentions

export type TextPart =
  { kind: "text"; text: string } | { kind: "track"; text: string; track: Track };

function escapeRegExp(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/** Split text into plain runs and mentions of track names (longest names first). */
export function splitMentions(text: string, tracks: Track[]): TextPart[] {
  const named = tracks.filter((t) => t.name.trim().length >= 2);
  if (named.length === 0 || !text) return [{ kind: "text", text }];
  const sorted = [...named].sort((a, b) => b.name.length - a.name.length);
  const pattern = new RegExp(
    `(?<![\\p{L}\\p{N}])(${sorted.map((t) => escapeRegExp(t.name.trim())).join("|")})(?![\\p{L}\\p{N}])`,
    "giu",
  );
  const parts: TextPart[] = [];
  let last = 0;
  for (const match of text.matchAll(pattern)) {
    const start = match.index;
    const found = match[0];
    const track = sorted.find((t) => t.name.trim().toLowerCase() === found.toLowerCase());
    if (!track) continue;
    if (start > last) parts.push({ kind: "text", text: text.slice(last, start) });
    parts.push({ kind: "track", text: found, track });
    last = start + found.length;
  }
  if (last < text.length) parts.push({ kind: "text", text: text.slice(last) });
  return parts;
}

/** The "@name" being typed right before the caret, or null. */
export function mentionAt(text: string, caret: number): { start: number; query: string } | null {
  const match = /(?:^|\s)@([^\s@]{0,40})$/u.exec(text.slice(0, caret));
  if (!match) return null;
  const query = match[1] ?? "";
  return { start: caret - query.length - 1, query };
}
