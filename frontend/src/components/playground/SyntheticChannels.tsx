/**
 * Playground only: the reactive channel list driven by a SYNTHETIC signal, so the outline
 * behaviour can be seen without loading audio. The app itself always reads the real
 * playback engine; this demo swaps the activity source through ActivityHubContext.
 */
import { useEffect, useMemo, useRef, useState } from "react";

import { ActivityHub, ActivityHubContext, type ActivitySource } from "../../audio/activity";
import type { Level } from "../../audio/engine";
import type { Track } from "../../api/types";
import { useTrackColors } from "../../design/trackColors";
import { Button } from "../ui/Button";
import { ChannelList } from "../studio/ChannelList";

const DEMO_PROJECT = "design-playground";
const SILENT: Level = { peakDb: -Infinity, rmsDb: -Infinity };

function fakeTrack(id: number, name: string, role: string, position: number): Track {
  return {
    id,
    session_id: 0,
    position,
    name,
    role,
    source_filename: `${name}.wav`,
    stored_filename: `${name}.wav`,
    file_path: "",
    format: "wav" as Track["format"],
    codec: "pcm_s24le",
    sample_rate: 48000,
    channels: 2,
    frames: 48000 * 30,
    duration_seconds: 30,
    bit_depth: 24,
    file_size: 0,
    sha256: "",
    start_offset_seconds: 0,
    gain_db: 0,
    pan: 0,
    mute: false,
    solo: false,
    effects: [],
    output_bus: null,
    sends: [],
    automation: [],
    level_curve: [],
    analyzed: false,
    created_at: "",
    updated_at: "",
  };
}

const INITIAL: Track[] = [
  fakeTrack(9001, "Kick", "drums", 0),
  fakeTrack(9002, "Bass", "bass", 1),
  fakeTrack(9003, "Lead vox", "vocals", 2),
  fakeTrack(9004, "Pad", "synth", 3),
];

/** Deterministic synthetic envelopes per track, in dBFS. */
function syntheticPeak(id: number, t: number): number {
  switch (id) {
    case 9001: {
      const phase = (t % 0.5) / 0.5;
      return -1.5 - phase * 70; // a hit every 500 ms
    }
    case 9002:
      return -14 + 4 * Math.sin(t * 2.1);
    case 9003: {
      const phrase = Math.sin(t * 0.9) > -0.2;
      return phrase ? -10 + 6 * Math.sin(t * 7.3) : -90;
    }
    case 9004: {
      const swell = (t % 6) / 6;
      return swell > 0.92 ? 0 : -30 + swell * 22; // clips briefly at the top of each swell
    }
    default:
      return -Infinity;
  }
}

class SyntheticSource implements ActivitySource {
  playing = false;
  tracks: Track[] = INITIAL;
  private started = performance.now();
  private listeners = new Set<() => void>();

  setPlaying(playing: boolean) {
    this.playing = playing;
    this.started = performance.now();
    for (const listener of this.listeners) listener();
  }

  trackLevels(id: number): Level[] {
    const track = this.tracks.find((item) => item.id === id);
    const soloing = this.tracks.some((item) => item.solo);
    if (!this.playing || !track || track.mute || (soloing && !track.solo)) return [SILENT, SILENT];
    const peak = syntheticPeak(id, (performance.now() - this.started) / 1000);
    const level = { peakDb: peak, rmsDb: peak - 8 };
    return [level, level];
  }

  masterLevels(): Level[] {
    let peak = -Infinity;
    for (const track of this.tracks) peak = Math.max(peak, this.trackLevels(track.id)[0]!.peakDb);
    const level = { peakDb: Math.min(peak, -0.5), rmsDb: peak - 9 };
    return [level, level];
  }

  isPlaying(): boolean {
    return this.playing;
  }

  subscribe(listener: () => void): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }
}

export function SyntheticChannels() {
  const source = useMemo(() => new SyntheticSource(), []);
  const hub = useMemo(() => new ActivityHub(source), [source]);
  const colorOf = useTrackColors(DEMO_PROJECT);
  const [tracks, setTracks] = useState(INITIAL);
  const [playing, setPlaying] = useState(false);
  const [selectedId, setSelectedId] = useState<number | undefined>(9003);
  const [processing, setProcessing] = useState(false);
  const processingIds = useMemo(() => new Set(processing ? [9002] : []), [processing]);
  const sourceRef = useRef(source);

  useEffect(() => {
    sourceRef.current.tracks = tracks;
  }, [tracks]);
  useEffect(() => () => sourceRef.current.setPlaying(false), []);

  const commit = (id: number, patch: { mute?: boolean; solo?: boolean; gain_db?: number }) =>
    setTracks((current) => current.map((t) => (t.id === id ? { ...t, ...patch } : t)));

  const shared = {
    projectId: DEMO_PROJECT,
    tracks,
    colorOf,
    selectedId,
    onSelect: setSelectedId,
    onCommitTrack: commit,
    processingIds,
  };

  return (
    <ActivityHubContext.Provider value={hub}>
      <div className="stack">
        <div className="row">
          <span className="tag">Synthetic signal — demo only</span>
          <Button
            size="sm"
            icon={playing ? "pause" : "play"}
            onClick={() => {
              source.setPlaying(!playing);
              setPlaying(!playing);
            }}
          >
            {playing ? "Stop signal" : "Play synthetic signal"}
          </Button>
          <Button size="sm" variant="ghost" onClick={() => setProcessing((on) => !on)}>
            {processing ? "Stop agent processing" : "Show agent processing"}
          </Button>
        </div>
        <div className="ds-channels">
          <div className="ds-channels-studio card">
            <ChannelList {...shared} variant="studio" rowHeight={72} />
          </div>
          <div className="ds-channels-rail card">
            <ChannelList
              {...shared}
              variant="compact"
              onReference={() => undefined}
              onInspect={() => undefined}
            />
          </div>
        </div>
      </div>
    </ActivityHubContext.Provider>
  );
}
