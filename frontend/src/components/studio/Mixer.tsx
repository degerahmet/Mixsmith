import type { Level } from "../../audio/engine";
import { formatDb, formatPan } from "../../audio/format";
import type { MasterBus, Track, TrackUpdate } from "../../api/types";
import { Fader } from "./Fader";
import { Meter } from "./Meter";

const formatGain = (db: number) => formatDb(db, "dB");

interface MixerProps {
  tracks: Track[];
  master: MasterBus | undefined;
  selectedId: number | undefined;
  playing: boolean;
  trackLevels: (id: number) => Level[];
  masterLevels: () => Level[];
  onSelect: (id: number) => void;
  onPreviewTrack: (id: number, changes: TrackUpdate) => void;
  onCommitTrack: (id: number, changes: TrackUpdate) => void;
  onPreviewMaster: (gainDb: number) => void;
  onCommitMaster: (gainDb: number) => void;
}

export function Mixer({
  tracks,
  master,
  selectedId,
  playing,
  trackLevels,
  masterLevels,
  onSelect,
  onPreviewTrack,
  onCommitTrack,
  onPreviewMaster,
  onCommitMaster,
}: MixerProps) {
  return (
    <section className="panel mixer" aria-labelledby="mixer-heading">
      <header className="panel-header">
        <h2 id="mixer-heading" className="panel-title">
          Mixer
        </h2>
        <span className="panel-hint">Live playback applies gain, pan, mute, and solo</span>
      </header>
      <div className="mixer-strips">
        {tracks.map((track) => (
          <div
            key={track.id}
            className="strip"
            data-selected={track.id === selectedId}
            data-muted={track.mute}
          >
            <button
              type="button"
              className="strip-name"
              title={track.name}
              aria-pressed={track.id === selectedId}
              onClick={() => onSelect(track.id)}
            >
              {track.name}
            </button>
            <Fader
              label={`${track.name} pan`}
              value={track.pan}
              min={-1}
              max={1}
              step={0.01}
              defaultValue={0}
              format={formatPan}
              onPreview={(pan) => onPreviewTrack(track.id, { pan })}
              onCommit={(pan) => onCommitTrack(track.id, { pan })}
            />
            <div className="strip-body">
              <Fader
                label={`${track.name} gain`}
                orientation="vertical"
                value={track.gain_db}
                min={-60}
                max={12}
                step={0.1}
                defaultValue={0}
                format={formatGain}
                onPreview={(gain_db) => onPreviewTrack(track.id, { gain_db })}
                onCommit={(gain_db) => onCommitTrack(track.id, { gain_db })}
              />
              <Meter read={() => trackLevels(track.id)} active={playing} label={track.name} />
            </div>
            <div className="strip-toggles">
              <button
                type="button"
                className="toggle toggle-mute"
                aria-pressed={track.mute}
                aria-label={`Mute ${track.name}`}
                onClick={() => onCommitTrack(track.id, { mute: !track.mute })}
              >
                M
              </button>
              <button
                type="button"
                className="toggle toggle-solo"
                aria-pressed={track.solo}
                aria-label={`Solo ${track.name}`}
                onClick={() => onCommitTrack(track.id, { solo: !track.solo })}
              >
                S
              </button>
            </div>
          </div>
        ))}
        <div className="strip strip-master">
          <span className="strip-name strip-name-static">Master</span>
          <div className="strip-spacer" aria-hidden="true" />
          <div className="strip-body">
            <Fader
              label="Master volume"
              orientation="vertical"
              value={master?.gain_db ?? 0}
              min={-60}
              max={12}
              step={0.1}
              defaultValue={0}
              format={formatGain}
              disabled={!master}
              onPreview={onPreviewMaster}
              onCommit={onCommitMaster}
            />
            <Meter read={masterLevels} active={playing} label="Master" showPeak />
          </div>
          <span className="strip-note">
            {master && master.effects.length > 0
              ? plural(master.effects.filter((e) => e.enabled).length, "effect")
              : "No effects"}
          </span>
        </div>
      </div>
    </section>
  );
}

function plural(count: number, noun: string): string {
  return `${count} ${noun}${count === 1 ? "" : "s"}`;
}
