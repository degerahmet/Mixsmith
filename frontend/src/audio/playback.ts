/**
 * The one playback controller for the whole app.
 *
 * A single PlaybackEngine lives above the router (see PlaybackProvider), so navigating
 * between the dashboard, the studio, Agent Only, and mastering, or resizing panels, never
 * restarts playback, resets the playhead, or decodes the same audio twice.
 *
 * The controller decides what the engine plays:
 * - the live mix of one session (every track, with live gain, pan, mute, and solo), or
 * - one rendered version of that session (a preview or export file).
 *
 * The engine keeps the last two versions loaded and running in sync, so an A/B switch is
 * a short crossfade at the same playhead.
 *
 * Per-track levels exist only for the live mix. While a render plays, per-track activity
 * reads silent and only master activity is real. Components must say so instead of
 * inventing channel activity.
 */
import { createContext, useContext, useEffect, useSyncExternalStore } from "react";

import { getMaster, listBuses, listTracks, playbackUrl, renderFileUrl } from "../api/audio";
import { getProject } from "../api/projects";
import type { Bus, Render, Track } from "../api/types";
import {
  type EngineSnapshot,
  type EngineTrack,
  type LoopRange,
  COMPARISON_GROUP,
  MIX_GROUP,
  PlaybackEngine,
} from "./engine";

/** Which session the engine is loaded with. */
export interface PlaybackSession {
  projectId: string;
  projectName: string;
  sessionId: number;
  sessionName: string;
}

export type PlaybackVersion =
  | { kind: "mix" }
  | {
      kind: "render";
      renderId: string;
      /** Short name for the transport, for example "Export · 14:02". */
      label: string;
      duration: number;
      /** Where an excerpt starts on the session's timeline, in seconds. */
      offset?: number;
      /** The audio file, when it is not the render's own file. */
      url?: string;
    };

/** One finished file in a comparison: the original, a master, or a reference track. */
export interface ComparisonSide {
  /** Stable name of this side, reported as the playing version's id. */
  key: string;
  label: string;
  url: string;
  duration: number;
  /** Where the file starts on the shared timeline (an excerpt starts later than zero). */
  offset?: number;
  /** Listening level for matched loudness, at most 0 dB. Files are never changed. */
  trimDb?: number;
}

export interface PlaybackState {
  session: PlaybackSession | null;
  /** The version that is audible. */
  version: PlaybackVersion;
  /** The version that takes over once its audio is decoded. */
  pending: PlaybackVersion | null;
  /** Why the last switch did not happen. */
  versionError: string | null;
  loop: boolean;
  /** The part to repeat, or null for the whole session. */
  loopRange: LoopRange | null;
  volume: number;
  /** True when the loaded session has at least one track (or a render is selected). */
  canPlay: boolean;
}

const LIVE_MIX: PlaybackVersion = { kind: "mix" };
const WHOLE_SESSION: LoopRange = { start: 0, end: Infinity };
const VOLUME_KEY = "mixsmith.playback.volume";

function readVolume(): number {
  const stored = Number(localStorage.getItem(VOLUME_KEY));
  return Number.isFinite(stored) && localStorage.getItem(VOLUME_KEY) !== null
    ? Math.min(1, Math.max(0, stored))
    : 1;
}

function sameVersion(a: PlaybackVersion, b: PlaybackVersion): boolean {
  if (a.kind === "mix" || b.kind === "mix") return a.kind === b.kind;
  return a.renderId === b.renderId && a.label === b.label && a.duration === b.duration;
}

/** Names a version everywhere: engine groups, trims, A/B picks. */
export function versionKey(version: PlaybackVersion): string {
  return version.kind === "mix" ? MIX_GROUP : version.renderId;
}

/**
 * A track as the engine plays it. The fader and mute of its bus are applied to the track,
 * which sounds the same as long as the bus has no effects; those are heard in renders.
 */
export function toEngineTracks(projectId: string, tracks: Track[], buses: Bus[]): EngineTrack[] {
  return tracks.map((track) => {
    const bus = buses.find((item) => item.id === track.output_bus);
    return {
      id: track.id,
      url: playbackUrl(projectId, track.id),
      duration: track.duration_seconds,
      offset: track.start_offset_seconds,
      gainDb: track.gain_db + (bus?.gain_db ?? 0),
      pan: track.pan,
      mute: track.mute || (bus?.mute ?? false),
      solo: track.solo,
      curve: track.level_curve,
    };
  });
}

export function sameSession(a: PlaybackSession | null, b: PlaybackSession | null): boolean {
  return a?.projectId === b?.projectId && a?.sessionId === b?.sessionId;
}

/** A finished, whole-session render that can stand as a version of the mix. */
export function isPlayableRender(render: Render): boolean {
  return render.status === "done" && render.file_name !== null;
}

export class PlaybackController {
  readonly engine = new PlaybackEngine();
  private tracks: EngineTrack[] = [];
  private masterGainDb = 0;
  private state: PlaybackState;
  private listeners = new Set<() => void>();

  constructor() {
    const volume = readVolume();
    this.engine.setOutputVolume(volume);
    this.state = {
      session: null,
      version: LIVE_MIX,
      pending: null,
      versionError: null,
      loop: false,
      loopRange: null,
      volume,
      canPlay: false,
    };
  }

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  getState = (): PlaybackState => this.state;

  private set(patch: Partial<PlaybackState>) {
    this.state = { ...this.state, ...patch };
    this.state.canPlay = this.state.version.kind === "render" || this.tracks.length > 0;
    for (const listener of this.listeners) listener();
  }

  /**
   * Keep the engine in step with a session's tracks and master gain. Called by every view
   * that shows a session (studio, Agent Only, mastering). Loading a different session
   * stops playback first; the same session updates in place and keeps playing.
   */
  loadSession(session: PlaybackSession, tracks: Track[], masterGainDb: number, buses: Bus[] = []) {
    const switching = !sameSession(this.state.session, session);
    if (switching) this.engine.clear();
    this.tracks = toEngineTracks(session.projectId, tracks, buses);
    this.masterGainDb = masterGainDb;
    const version = switching ? LIVE_MIX : this.state.version;
    // Edits also reach a live mix that waits in the background of an A/B comparison.
    if (version.kind === "mix" || this.engine.hasGroup(MIX_GROUP)) this.loadGroup(LIVE_MIX);
    const changed =
      switching ||
      this.state.session?.projectName !== session.projectName ||
      this.state.session?.sessionName !== session.sessionName;
    if (switching) {
      const { loop } = this.state;
      this.engine.setLoop(loop ? WHOLE_SESSION : null);
      this.set({ session, version, pending: null, versionError: null, loopRange: null });
    } else if (changed) this.set({ session });
    else if (this.state.canPlay !== (version.kind === "render" || this.tracks.length > 0)) {
      this.set({});
    }
  }

  private loadGroup(version: PlaybackVersion) {
    const session = this.state.session;
    if (version.kind === "mix") {
      this.engine.setGroup(MIX_GROUP, this.tracks, this.masterGainDb);
    } else if (session) {
      // A render already contains the master bus, so it plays at unity.
      this.engine.setGroup(version.renderId, [
        {
          id: 0,
          url: version.url ?? renderFileUrl(session.projectId, version.renderId),
          duration: version.duration,
          offset: version.offset ?? 0,
          gainDb: 0,
          pan: 0,
          mute: false,
          solo: false,
        },
      ]);
    }
  }

  /** Load a version ahead of a comparison, so that the first switch is instant too. */
  prepareVersion(version: PlaybackVersion) {
    if (this.state.session && !this.engine.hasGroup(versionKey(version))) this.loadGroup(version);
  }

  /**
   * Switch between the live mix and a rendered version without losing the playhead:
   * the position carries over and playback continues if it was running.
   */
  setVersion(version: PlaybackVersion) {
    if (!this.state.session) return;
    const target = this.state.pending ?? this.state.version;
    if (versionKey(target) === versionKey(version)) return;
    void this.switchVersion(version);
  }

  private async switchVersion(version: PlaybackVersion) {
    if (version.kind === "mix" || !this.engine.hasGroup(versionKey(version))) {
      this.loadGroup(version);
    }
    await this.activate(versionKey(version), version);
  }

  /** Make an engine group audible and report it as the playing version. */
  private async activate(group: string, version: PlaybackVersion) {
    const previous = this.state.version;
    const activation = this.engine.activate(group);
    // Paused playback switches at once; running playback waits for the decoded audio.
    if (this.engine.activeGroup === group) {
      if (!sameVersion(previous, version) || this.state.pending || this.state.versionError) {
        this.set({ version, pending: null, versionError: null });
      }
    } else {
      this.set({ pending: version, versionError: null });
    }
    const result = await activation;
    if (result === "active" && (this.state.pending || !sameVersion(this.state.version, version))) {
      this.set({ version, pending: null });
    }
    if (result === "failed") {
      const name = version.kind === "render" ? version.label : "the live mix";
      this.set({
        version: previous,
        pending: null,
        versionError: `Could not load ${name}.`,
      });
    }
  }

  /** Turn versions down while comparing, in dB by version key. Never saved or exported. */
  setTrims(trims: Readonly<Record<string, number>>) {
    this.engine.setTrims(trims);
  }

  // Comparison files keep one engine channel each, so an id always means the same audio.
  // Their ids are negative, apart from the track ids of the live mix.
  private comparisonIds = new Map<string, number>();

  /** Engine channel of a comparison file, for its load state. Undefined before it loads. */
  comparisonChannel(url: string): number | undefined {
    return this.comparisonIds.get(url);
  }

  /**
   * Load several finished files on one clock and hear one of them. Every side stays
   * decoded, so switching is a short fade at the same playhead position, never a reload.
   * `setVersion` leaves the comparison again.
   */
  setComparison(sides: ComparisonSide[], activeKey: string) {
    const active = sides.find((side) => side.key === activeKey);
    if (!this.state.session || !active) return;
    const tracks = sides.map((side): EngineTrack => {
      let id = this.comparisonIds.get(side.url);
      if (id === undefined) {
        id = -1 - this.comparisonIds.size;
        this.comparisonIds.set(side.url, id);
      }
      return {
        id,
        url: side.url,
        duration: side.duration,
        offset: side.offset ?? 0,
        gainDb: Math.min(0, side.trimDb ?? 0),
        pan: 0,
        mute: side.key !== activeKey,
        solo: false,
      };
    });
    this.engine.setGroup(COMPARISON_GROUP, tracks);
    const version: PlaybackVersion = {
      kind: "render",
      renderId: active.key,
      label: active.label,
      duration: active.duration,
    };
    void this.activate(COMPARISON_GROUP, version);
  }

  setLoop(loop: boolean) {
    this.engine.setLoop(loop ? (this.state.loopRange ?? WHOLE_SESSION) : null);
    this.set({ loop });
  }

  /** Repeat one part of the session, or null for all of it. */
  setLoopRange(loopRange: LoopRange | null) {
    const loop = loopRange !== null || this.state.loop;
    this.engine.setLoop(loop ? (loopRange ?? WHOLE_SESSION) : null);
    this.set({ loop, loopRange });
  }

  setVolume(volume: number) {
    this.engine.setOutputVolume(volume);
    try {
      localStorage.setItem(VOLUME_KEY, String(this.engine.volume));
    } catch {
      // Storage blocked: the volume still applies for this visit.
    }
    this.set({ volume: this.engine.volume });
  }

  toggle() {
    if (this.engine.getSnapshot().playing) this.engine.pause();
    else void this.engine.play();
  }

  /**
   * Quick playback from the dashboard: load a project's first session and play its live
   * mix. Does nothing new when that session is already loaded, apart from playing.
   */
  async playProject(projectId: string) {
    const project = await getProject(projectId);
    const first = project.sessions[0];
    if (!first) throw new Error("This project has no sessions.");
    const session: PlaybackSession = {
      projectId,
      projectName: project.name,
      sessionId: first.id,
      sessionName: first.name,
    };
    if (!sameSession(this.state.session, session)) {
      const [tracks, master, buses] = await Promise.all([
        listTracks(projectId, first.id),
        getMaster(projectId, first.id),
        listBuses(projectId, first.id),
      ]);
      if (tracks.length === 0) throw new Error("This project has no tracks yet.");
      this.loadSession(session, tracks, master.gain_db, buses);
    }
    await this.engine.play();
  }
}

export const PlaybackContext = createContext<PlaybackController | null>(null);

/** The app's playback controller. */
export function usePlaybackController(): PlaybackController {
  const controller = useContext(PlaybackContext);
  if (!controller) throw new Error("usePlaybackController needs a PlaybackProvider");
  return controller;
}

/** What is loaded: session, version, loop, volume. Re-renders only when it changes. */
export function usePlaybackState(): PlaybackState {
  const controller = usePlaybackController();
  return useSyncExternalStore(controller.subscribe, controller.getState);
}

/** Engine status: playing, duration, per-track load state. */
export function useEngineSnapshot(): EngineSnapshot {
  const { engine } = usePlaybackController();
  return useSyncExternalStore(engine.subscribe, engine.getSnapshot);
}

/**
 * Load a session into the shared engine and keep it in step with the tracks and master
 * gain. Unmounting does NOT stop playback: the transport keeps playing across pages.
 */
export function useSessionPlayback(
  session: PlaybackSession,
  tracks: Track[],
  masterGainDb: number,
  buses: Bus[],
) {
  const controller = usePlaybackController();
  const { projectId, projectName, sessionId, sessionName } = session;
  useEffect(() => {
    controller.loadSession(
      { projectId, projectName, sessionId, sessionName },
      tracks,
      masterGainDb,
      buses,
    );
  }, [controller, projectId, projectName, sessionId, sessionName, tracks, masterGainDb, buses]);
  const snapshot = useEngineSnapshot();
  return { controller, engine: controller.engine, snapshot };
}
