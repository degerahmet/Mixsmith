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
 * Per-track levels exist only for the live mix. While a render plays, the engine holds a
 * single channel with id RENDER_CHANNEL_ID, so per-track activity reads silent and only
 * master activity is real. Components must say so instead of inventing channel activity.
 */
import { createContext, useContext, useEffect, useSyncExternalStore } from "react";

import { getMaster, listTracks, playbackUrl, renderFileUrl } from "../api/audio";
import { getProject } from "../api/projects";
import type { Render, Track } from "../api/types";
import { type EngineSnapshot, type EngineTrack, PlaybackEngine } from "./engine";

/** Engine channel id used for a rendered file. Track ids are positive. */
export const RENDER_CHANNEL_ID = -1;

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
  version: PlaybackVersion;
  loop: boolean;
  volume: number;
  /** True when the loaded session has at least one track (or a render is selected). */
  canPlay: boolean;
}

const LIVE_MIX: PlaybackVersion = { kind: "mix" };
const VOLUME_KEY = "mixsmith.playback.volume";

function readVolume(): number {
  const stored = Number(localStorage.getItem(VOLUME_KEY));
  return Number.isFinite(stored) && localStorage.getItem(VOLUME_KEY) !== null
    ? Math.min(1, Math.max(0, stored))
    : 1;
}

export function toEngineTracks(projectId: string, tracks: Track[]): EngineTrack[] {
  return tracks.map((track) => ({
    id: track.id,
    url: playbackUrl(projectId, track.id),
    duration: track.duration_seconds,
    offset: track.start_offset_seconds,
    gainDb: track.gain_db,
    pan: track.pan,
    mute: track.mute,
    solo: track.solo,
  }));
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
    this.state = { session: null, version: LIVE_MIX, loop: false, volume, canPlay: false };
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
  loadSession(session: PlaybackSession, tracks: Track[], masterGainDb: number) {
    const switching = !sameSession(this.state.session, session);
    if (switching) {
      this.engine.stop();
      this.tracks = [];
    }
    this.tracks = toEngineTracks(session.projectId, tracks);
    this.masterGainDb = masterGainDb;
    const version = switching ? LIVE_MIX : this.state.version;
    if (version.kind === "mix") this.engine.setTracks(this.tracks, masterGainDb);
    const changed =
      switching ||
      this.state.session?.projectName !== session.projectName ||
      this.state.session?.sessionName !== session.sessionName;
    if (changed || switching) this.set({ session, version });
    else if (this.state.canPlay !== (version.kind === "render" || this.tracks.length > 0)) {
      this.set({});
    }
  }

  /**
   * Switch between the live mix and a rendered version without losing the playhead:
   * the position carries over and playback continues if it was running.
   */
  setVersion(version: PlaybackVersion) {
    const session = this.state.session;
    if (!session) return;
    const current = this.state.version;
    if (
      current.kind === version.kind &&
      (version.kind === "mix" ||
        (current.kind === "render" && current.renderId === version.renderId))
    ) {
      return;
    }
    const position = this.engine.position;
    if (version.kind === "mix") {
      this.engine.setTracks(this.tracks, this.masterGainDb);
    } else {
      // The render already contains the master bus, so it plays at unity.
      this.engine.setTracks(
        [
          {
            id: RENDER_CHANNEL_ID,
            url: renderFileUrl(session.projectId, version.renderId),
            duration: version.duration,
            offset: 0,
            gainDb: 0,
            pan: 0,
            mute: false,
            solo: false,
          },
        ],
        0,
      );
    }
    this.engine.seek(position);
    this.set({ version });
  }

  // Comparison files keep one engine channel each, so an id always means the same audio.
  private comparisonIds = new Map<string, number>();

  /** Engine channel of a comparison file, for its load state. Undefined before it loads. */
  comparisonChannel(url: string): number | undefined {
    return this.comparisonIds.get(url);
  }

  /**
   * Load several finished files on one clock and hear one of them. Every side stays
   * decoded, so switching is a 15 ms fade at the same playhead position, never a reload.
   * `setVersion` leaves the comparison again.
   */
  setComparison(sides: ComparisonSide[], activeKey: string) {
    const active = sides.find((side) => side.key === activeKey);
    if (!this.state.session || !active) return;
    const tracks = sides.map((side): EngineTrack => {
      let id = this.comparisonIds.get(side.url);
      if (id === undefined) {
        id = RENDER_CHANNEL_ID - 1 - this.comparisonIds.size;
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
    const before = [...this.engine.channelIds].sort().join();
    const position = this.engine.position;
    this.engine.setTracks(tracks, 0);
    // New files can change the timeline's length, so schedule its end again.
    if ([...this.engine.channelIds].sort().join() !== before) this.engine.seek(position);
    const { version } = this.state;
    if (
      version.kind !== "render" ||
      version.renderId !== active.key ||
      version.label !== active.label ||
      version.duration !== active.duration
    ) {
      this.set({
        version: {
          kind: "render",
          renderId: active.key,
          label: active.label,
          duration: active.duration,
        },
      });
    }
  }

  setLoop(loop: boolean) {
    this.engine.setLoop(loop);
    this.set({ loop });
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
      const [tracks, master] = await Promise.all([
        listTracks(projectId, first.id),
        getMaster(projectId, first.id),
      ]);
      if (tracks.length === 0) throw new Error("This project has no tracks yet.");
      this.loadSession(session, tracks, master.gain_db);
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
) {
  const controller = usePlaybackController();
  const { projectId, projectName, sessionId, sessionName } = session;
  useEffect(() => {
    controller.loadSession(
      { projectId, projectName, sessionId, sessionName },
      tracks,
      masterGainDb,
    );
  }, [controller, projectId, projectName, sessionId, sessionName, tracks, masterGainDb]);
  const snapshot = useEngineSnapshot();
  return { controller, engine: controller.engine, snapshot };
}
