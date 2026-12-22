/**
 * Audio activity: one shared requestAnimationFrame loop that turns real engine levels into
 * smooth per-element activity and writes it straight to the DOM.
 *
 * Components register an element with `useTrackActivity(ref, trackId)` or
 * `useMasterActivity(ref)`. While the engine plays (and the page is visible) the hub reads
 * `engine.trackLevels(id)` for every registered track and `engine.masterLevels()` once per
 * frame, smooths them with an envelope (fast attack, slow release), and sets on each element:
 *
 * - `--activity`: 0..1, the smoothed peak level mapped from -60..0 dBFS.
 * - `data-audible`: present while the signal is above the silence threshold.
 * - `data-hot`: present on strong transients (smoothed level above HOT_LEVEL). CSS may add a
 *   subtle glow here; it never animates a blur radius per frame.
 * - `data-clipping`: present for CLIP_HOLD_MS after a peak at or above CLIP_DB.
 *
 * No React state changes per frame. Levels are real: per-track levels are post-fader, so a
 * muted or non-soloed track is silent and never lights. While a rendered version plays, the
 * engine holds only the render channel, so track activity reads silent and only the master
 * is active. Reduced motion is handled in CSS: the level still shows (it is information),
 * flourishes like glow and transitions do not.
 */
import { createContext, type RefObject, useContext, useEffect, useMemo } from "react";

import type { Level, PlaybackEngine } from "./engine";
import { usePlaybackController } from "./playback";

/** Levels below this peak count as silence. */
export const SILENCE_DB = -60;
/** Peaks at or above this count as clipping. */
export const CLIP_DB = -0.1;
/** How long the clipping state holds after the last clipped peak. */
export const CLIP_HOLD_MS = 1000;
/** Envelope time constants. */
export const ATTACK_MS = 10;
export const RELEASE_MS = 300;
/** Smoothed level that counts as a strong transient. */
export const HOT_LEVEL = 0.86;

/** Anything that can feed the hub: the playback engine, or a synthetic demo signal. */
export interface ActivitySource {
  trackLevels(id: number): Level[];
  masterLevels(): Level[];
  isPlaying(): boolean;
  /** Called when `isPlaying()` may have changed. Returns an unsubscribe function. */
  subscribe(listener: () => void): () => void;
}

export function engineActivitySource(engine: PlaybackEngine): ActivitySource {
  return {
    trackLevels: (id) => engine.trackLevels(id),
    masterLevels: () => engine.masterLevels(),
    isPlaying: () => engine.getSnapshot().playing,
    subscribe: (listener) => engine.subscribe(listener),
  };
}

type Target = { kind: "track"; id: number } | { kind: "master" };

interface Entry {
  target: Target;
  env: number;
  /** Last written values, so the DOM is touched only on change. */
  written: string;
  audible: boolean;
  hot: boolean;
  clipping: boolean;
  clipUntil: number;
}

function peakOf(levels: Level[]): number {
  let peak = -Infinity;
  for (const level of levels) if (level.peakDb > peak) peak = level.peakDb;
  return peak;
}

function toLevel(db: number): number {
  if (!Number.isFinite(db)) return 0;
  return Math.min(1, Math.max(0, (db - SILENCE_DB) / -SILENCE_DB));
}

function setFlag(element: HTMLElement, name: string, on: boolean) {
  if (on) element.setAttribute(name, "");
  else element.removeAttribute(name);
}

/** One loop for every registered element of one source. */
export class ActivityHub {
  private entries = new Map<HTMLElement, Entry>();
  private frame = 0;
  private last = 0;
  private unsubscribe: (() => void) | null = null;

  constructor(private readonly source: ActivitySource) {}

  add(element: HTMLElement, target: Target): () => void {
    this.entries.set(element, {
      target,
      env: 0,
      written: "",
      audible: false,
      hot: false,
      clipping: false,
      clipUntil: 0,
    });
    this.write(element, this.entries.get(element)!, 0, false, false, false);
    if (this.entries.size === 1) this.attach();
    this.update();
    return () => {
      const entry = this.entries.get(element);
      if (entry) this.write(element, entry, 0, false, false, false);
      this.entries.delete(element);
      if (this.entries.size === 0) this.detach();
      this.update();
    };
  }

  private attach() {
    this.unsubscribe = this.source.subscribe(this.update);
    document.addEventListener("visibilitychange", this.update);
  }

  private detach() {
    this.unsubscribe?.();
    this.unsubscribe = null;
    document.removeEventListener("visibilitychange", this.update);
  }

  /** Start or stop the loop to match subscribers, playback, and page visibility. */
  private update = () => {
    const run = this.entries.size > 0 && this.source.isPlaying() && !document.hidden;
    if (run && !this.frame) {
      this.last = performance.now();
      this.frame = requestAnimationFrame(this.tick);
    } else if (!run && this.frame) {
      cancelAnimationFrame(this.frame);
      this.frame = 0;
      this.reset();
    } else if (!run) {
      this.reset();
    }
  };

  private reset() {
    for (const [element, entry] of this.entries) {
      entry.env = 0;
      entry.clipUntil = 0;
      this.write(element, entry, 0, false, false, false);
    }
  }

  private tick = (now: number) => {
    const dt = Math.max(0, Math.min(100, now - this.last));
    this.last = now;
    const attack = 1 - Math.exp(-dt / ATTACK_MS);
    const release = 1 - Math.exp(-dt / RELEASE_MS);
    let master: number | null = null;
    for (const [element, entry] of this.entries) {
      let peak: number;
      if (entry.target.kind === "master") {
        master ??= peakOf(this.source.masterLevels());
        peak = master;
      } else {
        peak = peakOf(this.source.trackLevels(entry.target.id));
      }
      const target = toLevel(peak);
      entry.env += (target - entry.env) * (target > entry.env ? attack : release);
      if (entry.env < 0.001) entry.env = 0;
      if (peak >= CLIP_DB) entry.clipUntil = now + CLIP_HOLD_MS;
      const audible = peak > SILENCE_DB || entry.env > 0.02;
      this.write(
        element,
        entry,
        entry.env,
        audible,
        audible && entry.env >= HOT_LEVEL,
        now < entry.clipUntil,
      );
    }
    this.frame = requestAnimationFrame(this.tick);
  };

  private write(
    element: HTMLElement,
    entry: Entry,
    level: number,
    audible: boolean,
    hot: boolean,
    clipping: boolean,
  ) {
    const text = level.toFixed(3);
    if (text !== entry.written) {
      element.style.setProperty("--activity", text);
      entry.written = text;
    }
    if (audible !== entry.audible) setFlag(element, "data-audible", (entry.audible = audible));
    if (hot !== entry.hot) setFlag(element, "data-hot", (entry.hot = hot));
    if (clipping !== entry.clipping) {
      setFlag(element, "data-clipping", (entry.clipping = clipping));
    }
  }
}

const hubs = new WeakMap<PlaybackEngine, ActivityHub>();

function hubFor(engine: PlaybackEngine): ActivityHub {
  let hub = hubs.get(engine);
  if (!hub) {
    hub = new ActivityHub(engineActivitySource(engine));
    hubs.set(engine, hub);
  }
  return hub;
}

/**
 * Overrides the activity source below it. Only for demos with a clearly labelled synthetic
 * signal (the design playground); the app always reads the real engine.
 */
export const ActivityHubContext = createContext<ActivityHub | null>(null);

function useActivityHub(): ActivityHub {
  const override = useContext(ActivityHubContext);
  const { engine } = usePlaybackController();
  return useMemo(() => override ?? hubFor(engine), [override, engine]);
}

function useActivity(
  ref: RefObject<HTMLElement | null>,
  kind: "track" | "master",
  id: number,
  enabled: boolean,
) {
  const hub = useActivityHub();
  useEffect(() => {
    const element = ref.current;
    if (!element || !enabled) return;
    return hub.add(element, kind === "master" ? { kind } : { kind, id });
  }, [hub, ref, kind, id, enabled]);
}

/** Drive `--activity`, `data-audible`, `data-hot`, `data-clipping` on `ref` from a track. */
export function useTrackActivity(
  ref: RefObject<HTMLElement | null>,
  trackId: number,
  enabled = true,
) {
  useActivity(ref, "track", trackId, enabled);
}

/** The same attributes, driven by the master bus. */
export function useMasterActivity(ref: RefObject<HTMLElement | null>, enabled = true) {
  useActivity(ref, "master", 0, enabled);
}
