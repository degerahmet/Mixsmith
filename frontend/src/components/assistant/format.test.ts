import { describe, expect, it } from "vitest";

import { contextLines, describeTool, mentionAt, parseContext, stateLabel } from "./format";

const call = (name: string, args: Record<string, unknown>) => ({
  call_id: "1",
  name,
  arguments: args,
  ok: true,
  summary: null,
});

describe("mentionAt", () => {
  it("finds the name being typed at the caret only", () => {
    expect(mentionAt("warm up @voc", 12)).toEqual({ start: 8, query: "voc" });
    expect(mentionAt("@", 1)).toEqual({ start: 0, query: "" });
    expect(mentionAt("me@example", 10)).toBeNull();
    expect(mentionAt("@voc please", 11)).toBeNull();
  });
});

describe("message context", () => {
  it("writes renders as text and still reads tracks from older messages", () => {
    const render = { kind: "render" as const, id: "abc", name: "Preview" };
    const track = { kind: "track" as const, id: 3, name: "Bass" };
    expect(contextLines([track, render])).toBe("[Renders: Preview (id abc)]");
    expect(parseContext("Hi\n\n[Tracks: Bass (id 3)]")).toEqual({
      text: "Hi",
      attachments: [track],
    });
  });
});

describe("describeTool", () => {
  it("marks effects without a track as the master bus, and reads as neither", () => {
    expect(describeTool(call("apply_eq", { session_id: 1 }), []).master).toBe(true);
    expect(describeTool(call("analyze_mix", { session_id: 1 }), []).master).toBe(false);
    expect(describeTool(call("apply_eq", { session_id: 1, track_id: 2 }), []).master).toBe(false);
  });
});

it("never says the assistant listens", () => {
  for (const state of ["analyzing", "evaluating", "planning"] as const) {
    expect(stateLabel(state)).not.toMatch(/listen|hear/i);
  }
  expect(stateLabel("rendering", 5.2)).toBe("Rendering a preview... 5 s");
});
