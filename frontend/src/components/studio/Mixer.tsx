import { useRef } from "react";

import { useMasterActivity, useTrackActivity } from "../../audio/activity";
import type { Level } from "../../audio/engine";
import { formatDb, formatPan } from "../../audio/format";
import { usePlaybackState } from "../../audio/playback";
import type { Bus, BusUpdate, Effect, MasterBus, Track, TrackUpdate } from "../../api/types";
import { CATEGORY_LABELS, type TrackColorInfo, trackStyle } from "../../design/trackColors";
import { IconButton } from "../ui/Button";
import { Slider } from "../ui/Controls";
import { Icon } from "../ui/Icon";
import { Knob } from "../ui/Knob";
import { Tooltip } from "../ui/Tooltip";
import { ChannelGlyph } from "./ChannelList";
import { Meter } from "./Meter";

const formatGain = (db: number) => formatDb(db, "dB");

function enabledCount(effects: Effect[]): number {
  return effects.filter((effect) => effect.enabled).length;
}

function EffectsBadge({
  name,
  effects,
  onClick,
}: {
  name: string;
  effects: Effect[];
  onClick?: () => void;
}) {
  const count = enabledCount(effects);
  const label = count === 0 ? "No effects" : `${count} effect${count === 1 ? "" : "s"} on`;
  const content = (
    <>
      <Icon name="sliders" size={13} />
      <span className="tech">{count}</span>
    </>
  );
  return (
    <Tooltip content={onClick ? `${label}. Open effects` : label}>
      {onClick ? (
        <button
          type="button"
          className="strip-fx"
          data-active={count > 0 || undefined}
          aria-label={`${name}: ${label}. Open effects`}
          onClick={onClick}
        >
          {content}
        </button>
      ) : (
        <span
          className="strip-fx"
          data-active={count > 0 || undefined}
          role="img"
          aria-label={`${name}: ${label}`}
        >
          {content}
        </span>
      )}
    </Tooltip>
  );
}

/** What the effects panel can edit: a track by id, a bus, or the master bus. */
export type EffectsTarget = number | `bus:${string}` | "master";

interface MixerProps {
  tracks: Track[];
  buses: Bus[];
  colorOf: (track: Track) => TrackColorInfo;
  master: MasterBus | undefined;
  selectedId: number | undefined;
  playing: boolean;
  trackLevels: (id: number) => Level[];
  masterLevels: () => Level[];
  onSelect: (id: number) => void;
  onPreviewTrack: (id: number, changes: TrackUpdate) => void;
  onCommitTrack: (id: number, changes: TrackUpdate) => void;
  onPreviewBus: (id: string, changes: BusUpdate) => void;
  onCommitBus: (id: string, changes: BusUpdate) => void;
  onAddBus: () => void;
  onPreviewMaster: (gainDb: number) => void;
  onCommitMaster: (gainDb: number) => void;
  onOpenEffects: (target: EffectsTarget) => void;
  /** Track ids an assistant run is processing right now. */
  processingIds?: ReadonlySet<number>;
}

interface StripProps {
  track: Track;
  info: TrackColorInfo;
  selected: boolean;
  playing: boolean;
  live: boolean;
  processing: boolean;
  trackLevels: (id: number) => Level[];
  onSelect: (id: number) => void;
  onPreviewTrack: (id: number, changes: TrackUpdate) => void;
  onCommitTrack: (id: number, changes: TrackUpdate) => void;
  onOpenEffects: (target: EffectsTarget) => void;
}

function ChannelStrip({
  track,
  info,
  selected,
  playing,
  live,
  processing,
  trackLevels,
  onSelect,
  onPreviewTrack,
  onCommitTrack,
  onOpenEffects,
}: StripProps) {
  const ref = useRef<HTMLDivElement>(null);
  useTrackActivity(ref, track.id, playing && live && !track.mute);
  const category = CATEGORY_LABELS[info.category];
  return (
    <div
      ref={ref}
      className="strip"
      role="group"
      aria-label={`${track.name} channel strip`}
      data-selected={selected || undefined}
      data-muted={track.mute || undefined}
      data-solo={track.solo || undefined}
      data-processing={processing || undefined}
      style={trackStyle(info.color)}
    >
      <span className="strip-ring" aria-hidden="true" />
      <button
        type="button"
        className="strip-name"
        title={`${track.name} (${category})`}
        aria-label={`${track.name} (${category})${selected ? ", selected" : ""}`}
        aria-pressed={selected}
        onClick={() => onSelect(track.id)}
      >
        <span className="strip-glyph">
          <ChannelGlyph info={info} size={14} />
        </span>
        <span className="strip-name-text">{track.name}</span>
      </button>
      <div className="strip-pan">
        <Knob
          label="Pan"
          ariaLabel={`${track.name} pan`}
          hideLabel
          value={track.pan}
          min={-1}
          max={1}
          step={0.01}
          origin={0}
          defaultValue={0}
          size={34}
          format={formatPan}
          onPreview={(pan) => onPreviewTrack(track.id, { pan })}
          onCommit={(pan) => onCommitTrack(track.id, { pan })}
        />
      </div>
      <div className="strip-body">
        <Slider
          className="strip-fader"
          label={`${track.name} gain`}
          orientation="vertical"
          value={track.gain_db}
          min={-60}
          max={12}
          step={0.1}
          defaultValue={0}
          origin={0}
          format={formatGain}
          onPreview={(gain_db) => onPreviewTrack(track.id, { gain_db })}
          onCommit={(gain_db) => onCommitTrack(track.id, { gain_db })}
        />
        <Meter
          read={() => trackLevels(track.id)}
          active={playing && live}
          label={track.name}
          clipLatch
        />
      </div>
      <div className="strip-toggles">
        <button
          type="button"
          className="toggle toggle-mute"
          aria-pressed={track.mute}
          aria-label={`Mute ${track.name}`}
          title={track.mute ? "Unmute" : "Mute"}
          onClick={() => onCommitTrack(track.id, { mute: !track.mute })}
        >
          M
        </button>
        <button
          type="button"
          className="toggle toggle-solo"
          aria-pressed={track.solo}
          aria-label={`Solo ${track.name}`}
          title={track.solo ? "Unsolo" : "Solo"}
          onClick={() => onCommitTrack(track.id, { solo: !track.solo })}
        >
          S
        </button>
        <EffectsBadge
          name={track.name}
          effects={track.effects}
          onClick={() => onOpenEffects(track.id)}
        />
      </div>
      {processing && (
        <span className="strip-processing" role="status">
          <Icon name="refresh" size={11} active animation="spin" />
          Processing
        </span>
      )}
    </div>
  );
}

function BusStrip({
  bus,
  feeds,
  onPreviewBus,
  onCommitBus,
  onOpenEffects,
}: {
  bus: Bus;
  /** How many tracks go through the bus or send to it. */
  feeds: number;
} & Pick<MixerProps, "onPreviewBus" | "onCommitBus" | "onOpenEffects">) {
  return (
    <div
      className="strip strip-bus"
      role="group"
      aria-label={`${bus.name} bus strip`}
      data-muted={bus.mute || undefined}
    >
      <span className="strip-name strip-name-static" title={bus.name}>
        <Icon name="layers" size={14} />
        <span className="strip-name-text">{bus.name}</span>
      </span>
      <div className="strip-pan strip-bus-feeds">
        {feeds} {feeds === 1 ? "track" : "tracks"}
      </div>
      <div className="strip-body">
        <Slider
          className="strip-fader"
          label={`${bus.name} bus gain`}
          orientation="vertical"
          value={bus.gain_db}
          min={-60}
          max={12}
          step={0.1}
          defaultValue={0}
          origin={0}
          format={formatGain}
          onPreview={(gain_db) => onPreviewBus(bus.id, { gain_db })}
          onCommit={(gain_db) => onCommitBus(bus.id, { gain_db })}
        />
      </div>
      <div className="strip-toggles">
        <button
          type="button"
          className="toggle toggle-mute"
          aria-pressed={bus.mute}
          aria-label={`Mute ${bus.name} bus`}
          title={bus.mute ? "Unmute" : "Mute"}
          onClick={() => onCommitBus(bus.id, { mute: !bus.mute })}
        >
          M
        </button>
        <EffectsBadge
          name={`${bus.name} bus`}
          effects={bus.effects}
          onClick={() => onOpenEffects(`bus:${bus.id}`)}
        />
      </div>
    </div>
  );
}

function MasterStrip({
  master,
  playing,
  masterLevels,
  onPreviewMaster,
  onCommitMaster,
  onOpenEffects,
}: Pick<
  MixerProps,
  "master" | "playing" | "masterLevels" | "onPreviewMaster" | "onCommitMaster" | "onOpenEffects"
>) {
  const ref = useRef<HTMLDivElement>(null);
  useMasterActivity(ref, playing);
  return (
    <div ref={ref} className="strip strip-master" role="group" aria-label="Master strip">
      <span className="strip-ring" aria-hidden="true" />
      <span className="strip-name strip-name-static">
        <Icon name="headphones" size={14} />
        <span className="strip-name-text">Master</span>
      </span>
      <div className="strip-pan strip-pan-empty" aria-hidden="true" />
      <div className="strip-body">
        <Slider
          className="strip-fader"
          label="Master volume"
          orientation="vertical"
          value={master?.gain_db ?? 0}
          min={-60}
          max={12}
          step={0.1}
          defaultValue={0}
          origin={0}
          format={formatGain}
          disabled={!master}
          onPreview={onPreviewMaster}
          onCommit={onCommitMaster}
        />
        <Meter read={masterLevels} active={playing} label="Master" showPeak clipLatch />
      </div>
      <div className="strip-toggles">
        <EffectsBadge
          name="Master"
          effects={master?.effects ?? []}
          onClick={() => onOpenEffects("master")}
        />
      </div>
    </div>
  );
}

/**
 * Channel strips: color and icon (or emoji), name, pan knob, gain fader with its exact dB
 * value, a real level meter with a latched clip indicator, mute and solo, and the number of
 * active effects. Meters and activity read Web Audio analysers and write to the DOM
 * directly; they only run while playing. Strips scroll horizontally and the fader follows
 * the panel height, so the mixer stays usable at any size.
 */
export function Mixer({
  tracks,
  buses,
  colorOf,
  master,
  selectedId,
  playing,
  trackLevels,
  masterLevels,
  onSelect,
  onPreviewTrack,
  onCommitTrack,
  onPreviewBus,
  onCommitBus,
  onAddBus,
  onPreviewMaster,
  onCommitMaster,
  onOpenEffects,
  processingIds,
}: MixerProps) {
  const { version } = usePlaybackState();
  const live = version.kind === "mix";
  return (
    <div className="mixer-wrap">
      {!live && (
        <p className="mixer-render-note" role="note">
          <Icon name="disc" size={13} animation="none" />
          Playing a rendered version: only the master meter is live. Per-track activity is available
          for the live mix only.
        </p>
      )}
      <div className="mixer-strips" data-lenis-prevent data-live={live}>
        {tracks.map((track) => (
          <ChannelStrip
            key={track.id}
            track={track}
            info={colorOf(track)}
            selected={track.id === selectedId}
            playing={playing}
            live={live}
            processing={processingIds?.has(track.id) ?? false}
            trackLevels={trackLevels}
            onSelect={onSelect}
            onPreviewTrack={onPreviewTrack}
            onCommitTrack={onCommitTrack}
            onOpenEffects={onOpenEffects}
          />
        ))}
        {buses.map((bus) => (
          <BusStrip
            key={bus.id}
            bus={bus}
            feeds={
              tracks.filter(
                (track) =>
                  track.output_bus === bus.id || track.sends.some((send) => send.bus === bus.id),
              ).length
            }
            onPreviewBus={onPreviewBus}
            onCommitBus={onCommitBus}
            onOpenEffects={onOpenEffects}
          />
        ))}
        {tracks.length > 0 && (
          <div className="strip-add">
            <IconButton icon="plus" label="Add bus" onClick={onAddBus} />
          </div>
        )}
        <MasterStrip
          master={master}
          playing={playing}
          masterLevels={masterLevels}
          onPreviewMaster={onPreviewMaster}
          onCommitMaster={onCommitMaster}
          onOpenEffects={onOpenEffects}
        />
      </div>
    </div>
  );
}
