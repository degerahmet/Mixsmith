/**
 * Follow an assistant run over server-sent events. The run lives in the backend; this
 * only watches it. A dropped connection is reopened after the last event seen, and events
 * that arrive twice are ignored.
 */
import { ApiError } from "./client";
import type { RunEvent } from "./types";

const ENDINGS = new Set(["run.completed", "run.cancelled", "run.failed"]);
const MAX_FAILURES = 8;
const FIRST_WAIT_MS = 250;
const MAX_WAIT_MS = 5000;

/** Split a server-sent event stream into the JSON of its `data:` lines. */
export class SseParser {
  private buffer = "";

  push(chunk: string): RunEvent[] {
    this.buffer += chunk;
    const blocks = this.buffer.split(/\r?\n\r?\n/);
    this.buffer = blocks.pop() ?? "";
    const events: RunEvent[] = [];
    for (const block of blocks) {
      const data = block
        .split(/\r?\n/)
        .filter((line) => line.startsWith("data:"))
        .map((line) => line.slice(5).trimStart())
        .join("\n");
      if (data) events.push(JSON.parse(data) as RunEvent);
    }
    return events;
  }
}

const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/**
 * Calls `onEvent` for each event in order and resolves after the run's last one. Rejects
 * when the server says the run does not exist, or stays unreachable.
 */
export async function followRun(url: string, onEvent: (event: RunEvent) => void): Promise<void> {
  let last = 0;
  let failures = 0;
  for (;;) {
    try {
      const response = await fetch(last > 0 ? `${url}?after=${last}` : url, {
        headers: { Accept: "text/event-stream" },
      });
      if (response.status >= 400 && response.status < 500) {
        throw new ApiError(response.status, "This reply is no longer available.");
      }
      if (!response.ok || !response.body) throw new Error(`Status ${response.status}`);
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      const parser = new SseParser();
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        for (const event of parser.push(decoder.decode(value, { stream: true }))) {
          if (event.seq <= last) continue;
          last = event.seq;
          failures = 0;
          onEvent(event);
          if (ENDINGS.has(event.type)) {
            void reader.cancel().catch(() => undefined);
            return;
          }
        }
      }
    } catch (error) {
      if (error instanceof ApiError) throw error;
    }
    failures += 1;
    if (failures > MAX_FAILURES) {
      throw new ApiError(
        0,
        "Lost the connection to Mixsmith. The assistant may still be working; reload to check.",
      );
    }
    await wait(Math.min(FIRST_WAIT_MS * 2 ** (failures - 1), MAX_WAIT_MS));
  }
}
