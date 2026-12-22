import { afterEach, describe, expect, it, vi } from "vitest";

import { followRun, SseParser } from "./runStream";
import type { RunEvent } from "./types";

const line = (seq: number, type: string, data: object = {}) =>
  `id: ${seq}\nevent: ${type}\ndata: ${JSON.stringify({ run_id: "r", seq, type, data })}\n\n`;

afterEach(() => vi.unstubAllGlobals());

describe("SseParser", () => {
  it("joins events split across chunks and skips comments", () => {
    const parser = new SseParser();
    const text = `: keep-alive\n\n${line(1, "message.delta", { text: "héllo" })}`;
    expect(parser.push(text.slice(0, 40))).toEqual([]);
    expect(parser.push(text.slice(40)).map((e) => e.seq)).toEqual([1]);
  });
});

describe("followRun", () => {
  it("reconnects after the last event and ignores repeats", async () => {
    const urls: string[] = [];
    const bodies = [
      line(1, "run.started") + line(2, "message.delta", { text: "a" }),
      // The server may repeat what was already seen.
      line(2, "message.delta", { text: "a" }) + line(3, "run.completed"),
    ];
    vi.stubGlobal("fetch", (url: string) => {
      urls.push(url);
      return Promise.resolve(new Response(bodies[urls.length - 1]));
    });
    const seen: RunEvent[] = [];
    await followRun("/events", (event) => seen.push(event));
    expect(seen.map((e) => e.seq)).toEqual([1, 2, 3]);
    expect(urls).toEqual(["/events", "/events?after=2"]);
  });

  it("stops when the run does not exist", async () => {
    vi.stubGlobal("fetch", () => Promise.resolve(new Response("{}", { status: 404 })));
    await expect(followRun("/events", () => undefined)).rejects.toThrow("no longer available");
  });
});
