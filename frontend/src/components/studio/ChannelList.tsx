/**
 * Track channel list with audio-reactive outlines.
 *
 * - variant "studio": the Studio's left column, rows of `rowHeight` px aligned with the
 *   timeline lanes: icon or emoji, name, color and emoji picker, gain, effects, mute, solo.
 * - variant "compact": Agent Only's narrow icon rail. Each channel is a tile with its icon
 *   (or emoji) in its track color; the name shows in a tooltip, and clicking (or Enter)
 *   selects the channel and opens a popover with mute, solo, reference in chat, details,
 *   effects, and color and emoji.
 *
 * The outline lights in the track's color from the real post-fader level of that track
 * (see `audio/activity.ts`): several tracks light at once, muted or non-soloed tracks stay
 * dark because they are silent. While a rendered version plays there are no per-track
 * levels, so channels stay unlit and the header says so and shows master activity instead.
 */
import { Popover as PopoverPrimitive, Tooltip as TooltipPrimitive } from "radix-ui";
import { type CSSProperties, type Ref, type UIEvent, useRef, useState } from "react";

import { useMasterActivity, useTrackActivity } from "../../audio/activity";
import { formatDb, formatTime } from "../../audio/format";
import { usePlaybackState } from "../../audio/playback";
import type { Track } from "../../api/types";
import {
  CATEGORY_ICONS,
  CATEGORY_LABELS,
  type TrackColorInfo,
  trackStyle,
} from "../../design/trackColors";
import { IconButton } from "../ui/Button";
import { Slider } from "../ui/Controls";
import { Icon } from "../ui/Icon";
import { Tooltip } from "../ui/Tooltip";
import { TrackAppearanceEditor, TrackColorPicker } from "./TrackColorPicker";

type TrackPatch = { mute?: boolean; solo?: boolean; gain_db?: number };

export interface ChannelListProps {
  projectId: string;
  tracks: Track[];
  colorOf: (track: Track) => TrackColorInfo;
  selectedId: number | undefined;
  onSelect: (id: number) => void;
  /** Persist mute, solo, or gain (same as useUpdateTrack().commit). */
  onCommitTrack: (id: number, patch: { mute?: boolean; solo?: boolean; gain_db?: number }) => void;
  /** "studio": rows of `rowHeight` px aligned with timeline lanes. "compact": Agent Only. */
  variant: "studio" | "compact";
  /** Studio row height in px, shared with the timeline lanes. */
  rowHeight?: number;
  /** Scroll container ref and handler, so the timeline can sync vertical scrolling. */
  scrollRef?: Ref<HTMLDivElement>;
  onScroll?: (event: UIEvent<HTMLDivElement>) => void;
  /** Track ids an assistant run is processing right now (distinct from audible). */
  processingIds?: ReadonlySet<number>;
  /** Agent Only: reference a track in the conversation. */
  onReference?: (track: Track) => void;
  /** Open the effects or details for a track. */
  onInspect?: (id: number) => void;
  /**
   * Live gain preview while dragging (same as useUpdateTrack().preview). Without it the
   * gain control still works and commits when the gesture ends.
   */
  onPreviewTrack?: (id: number, patch: TrackPatch) => void;
  /**
   * Studio only: height in px of the header above the scroll area, so the first row lines
   * up with the first timeline lane (default 28, the timeline ruler height).
   */
  headerHeight?: number;
  /** Header title and list name (default "Tracks"). */
  title?: string;
}

const formatGain = (db: number) => formatDb(db, "dB");
const RENDER_NOTE = "Per-track activity is available for the live mix only.";

function enabledEffects(track: Track): number {
  return track.effects.filter((effect) => effect.enabled).length;
}

/** The channel's emoji (decorative) or its category icon. */
export function ChannelGlyph({ info, size = 15 }: { info: TrackColorInfo; size?: number }) {
  if (info.emoji) {
    return (
      <span className="channel-emoji" aria-hidden="true" style={{ fontSize: size }}>
        {info.emoji}
      </span>
    );
  }
  return <Icon name={CATEGORY_ICONS[info.category]} size={size} />;
}

/** Master activity: a small real level bar for the list header. */
function MasterActivity() {
  const ref = useRef<HTMLSpanElement>(null);
  useMasterActivity(ref);
  return (
    <span ref={ref} className="activity-meter" role="img" aria-label="Master output activity">
      <span className="activity-meter-fill" />
    </span>
  );
}

function TrackInfo({ track, info }: { track: Track; info: TrackColorInfo }) {
  const channels =
    track.channels === 1 ? "Mono" : track.channels === 2 ? "Stereo" : `${track.channels} ch`;
  const rows: [string, string, boolean][] = [
    ["Category", CATEGORY_LABELS[info.category], false],
    ["Role", track.role ?? "Not set", false],
    ["Format", track.format.toUpperCase(), true],
    ["Sample rate", `${(track.sample_rate / 1000).toFixed(1)} kHz`, true],
    ["Bit depth", track.bit_depth ? `${track.bit_depth}-bit` : "n/a", true],
    ["Channels", channels, false],
    ["Duration", formatTime(track.duration_seconds), true],
    ["Gain", formatGain(track.gain_db), true],
  ];
  return (
    <dl className="channel-info">
      {rows.map(([label, value, tech]) => (
        <div key={label} className="channel-info-row">
          <dt>{label}</dt>
          <dd className={tech ? "tech" : undefined}>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

/** Text flags for states that must not rely on color: solo, mute, clip, processing. */
function ChannelFlags({ track, processing }: { track: Track; processing: boolean }) {
  return (
    <div className="channel-flags">
      {track.solo && (
        <span className="channel-flag channel-flag-solo" title="Soloed">
          S<span className="visually-hidden">oloed</span>
        </span>
      )}
      {track.mute && (
        <span className="channel-flag channel-flag-mute" title="Muted">
          M<span className="visually-hidden">uted</span>
        </span>
      )}
      <span className="channel-flag channel-flag-clip" title="Clipping">
        <Icon name="alert" size={11} animation="none" />
        CLIP
      </span>
      {processing && (
        <span className="channel-flag channel-flag-processing" role="status">
          <Icon name="refresh" size={11} active animation="spin" />
          Processing
        </span>
      )}
    </div>
  );
}

function MuteSolo({
  track,
  onCommitTrack,
}: {
  track: Track;
  onCommitTrack: (id: number, patch: TrackPatch) => void;
}) {
  return (
    <div className="channel-toggles">
      <button
        type="button"
        className="channel-toggle channel-toggle-mute"
        aria-pressed={track.mute}
        aria-label={`Mute ${track.name}`}
        title={track.mute ? "Unmute" : "Mute"}
        onClick={() => onCommitTrack(track.id, { mute: !track.mute })}
      >
        M
      </button>
      <button
        type="button"
        className="channel-toggle channel-toggle-solo"
        aria-pressed={track.solo}
        aria-label={`Solo ${track.name}`}
        title={track.solo ? "Unsolo" : "Solo"}
        onClick={() => onCommitTrack(track.id, { solo: !track.solo })}
      >
        S
      </button>
    </div>
  );
}

interface RowProps {
  projectId: string;
  track: Track;
  info: TrackColorInfo;
  selected: boolean;
  processing: boolean;
  live: boolean;
  onSelect: (id: number) => void;
  onCommitTrack: (id: number, patch: TrackPatch) => void;
  onPreviewTrack?: (id: number, patch: TrackPatch) => void;
  onReference?: (track: Track) => void;
  onInspect?: (id: number) => void;
}

function stateWords(track: Track, processing: boolean): string {
  const words = [track.mute && "muted", track.solo && "soloed", processing && "processing"];
  const list = words.filter(Boolean).join(", ");
  return list ? `, ${list}` : "";
}

/** One studio row, exactly one timeline lane tall. */
function ChannelRow({
  projectId,
  track,
  info,
  selected,
  processing,
  live,
  onSelect,
  onCommitTrack,
  onPreviewTrack,
  onInspect,
}: RowProps) {
  const ref = useRef<HTMLDivElement>(null);
  // Muted tracks are silent anyway; skipping them saves work and guarantees they stay dark.
  useTrackActivity(ref, track.id, live && !track.mute);
  const [draftGain, setDraftGain] = useState<number | null>(null);
  const gain = draftGain ?? track.gain_db;
  const fx = enabledEffects(track);
  const fxLabel = fx === 0 ? "No effects" : `${fx} effect${fx === 1 ? "" : "s"} on`;
  const category = CATEGORY_LABELS[info.category];

  return (
    <div role="listitem" className="channel-slot">
      <div
        ref={ref}
        className="channel"
        data-selected={selected || undefined}
        data-muted={track.mute || undefined}
        data-solo={track.solo || undefined}
        data-processing={processing || undefined}
        style={trackStyle(info.color)}
      >
        <span className="channel-ring" aria-hidden="true" />
        <div className="channel-top">
          <button
            type="button"
            className="channel-select"
            aria-pressed={selected}
            aria-label={`${track.name} (${category})${stateWords(track, processing)}`}
            title={`${track.name} (${category})`}
            onClick={() => onSelect(track.id)}
          >
            <span className="channel-icon">
              <ChannelGlyph info={info} />
            </span>
            <span className="channel-name type-track">{track.name}</span>
            {track.mute && (
              <span className="channel-muted-icon">
                <Icon name="volume-off" size={13} animation="none" />
              </span>
            )}
          </button>
          <TrackColorPicker
            projectId={projectId}
            trackId={track.id}
            trackName={track.name}
            info={info}
          />
          <MuteSolo track={track} onCommitTrack={onCommitTrack} />
        </div>

        <div className="channel-bottom">
          <Slider
            className="channel-gain"
            label={`${track.name} gain`}
            value={gain}
            min={-60}
            max={12}
            step={0.1}
            defaultValue={0}
            origin={0}
            format={formatGain}
            onPreview={(gain_db) => {
              setDraftGain(gain_db);
              onPreviewTrack?.(track.id, { gain_db });
            }}
            onCommit={(gain_db) => {
              setDraftGain(null);
              onCommitTrack(track.id, { gain_db });
            }}
          />
          <Tooltip content={onInspect ? `${fxLabel}. Open effects` : fxLabel}>
            {onInspect ? (
              <button
                type="button"
                className="channel-fx"
                data-active={fx > 0 || undefined}
                aria-label={`${track.name}: ${fxLabel}. Open effects`}
                onClick={() => onInspect(track.id)}
              >
                <Icon name="sliders" size={13} />
                <span className="tech">{fx}</span>
              </button>
            ) : (
              <span
                className="channel-fx"
                data-active={fx > 0 || undefined}
                role="img"
                aria-label={`${track.name}: ${fxLabel}`}
              >
                <Icon name="sliders" size={13} />
                <span className="tech">{fx}</span>
              </span>
            )}
          </Tooltip>
          <span className="channel-level" aria-hidden="true">
            <span className="channel-level-fill" />
          </span>
          <ChannelFlags track={track} processing={processing} />
        </div>
      </div>
    </div>
  );
}

/** One tile of the Agent Only icon rail. */
function ChannelTile({
  projectId,
  track,
  info,
  selected,
  processing,
  live,
  onSelect,
  onCommitTrack,
  onReference,
  onInspect,
}: RowProps) {
  const ref = useRef<HTMLDivElement>(null);
  useTrackActivity(ref, track.id, live && !track.mute);
  const [open, setOpen] = useState(false);
  const [view, setView] = useState<"main" | "appearance">("main");
  const category = CATEGORY_LABELS[info.category];
  const fx = enabledEffects(track);

  return (
    <div role="listitem" className="channel-slot">
      <div
        ref={ref}
        className="channel-tile-wrap"
        data-selected={selected || undefined}
        data-muted={track.mute || undefined}
        data-solo={track.solo || undefined}
        data-processing={processing || undefined}
        style={trackStyle(info.color)}
      >
        <PopoverPrimitive.Root
          open={open}
          onOpenChange={(next) => {
            setOpen(next);
            if (!next) setView("main");
          }}
        >
          <TooltipPrimitive.Root>
            <TooltipPrimitive.Trigger asChild>
              <PopoverPrimitive.Trigger asChild>
                <button
                  type="button"
                  className="channel-tile"
                  aria-pressed={selected}
                  aria-label={`${track.name} (${category})${stateWords(track, processing)}`}
                  onClick={() => onSelect(track.id)}
                >
                  <span className="channel-ring" aria-hidden="true" />
                  <span className="channel-tile-glyph">
                    <ChannelGlyph info={info} size={20} />
                  </span>
                  <span className="channel-tile-badges" aria-hidden="true">
                    {track.solo && <span className="tile-badge tile-badge-solo">S</span>}
                    {track.mute && (
                      <span className="tile-badge tile-badge-mute">
                        <Icon name="volume-off" size={10} animation="none" />
                      </span>
                    )}
                    <span className="tile-badge tile-badge-clip">
                      <Icon name="alert" size={10} animation="none" />
                    </span>
                    {processing && (
                      <span className="tile-badge tile-badge-processing">
                        <Icon name="refresh" size={10} active animation="spin" />
                      </span>
                    )}
                  </span>
                </button>
              </PopoverPrimitive.Trigger>
            </TooltipPrimitive.Trigger>
            {!open && (
              <TooltipPrimitive.Portal>
                <TooltipPrimitive.Content className="tooltip" side="right" sideOffset={10}>
                  {track.name}
                  {processing ? " · Processing" : ""}
                </TooltipPrimitive.Content>
              </TooltipPrimitive.Portal>
            )}
          </TooltipPrimitive.Root>
          <PopoverPrimitive.Portal>
            <PopoverPrimitive.Content
              className="popover channel-pop"
              side="right"
              align="start"
              sideOffset={10}
              collisionPadding={12}
              aria-label={`${track.name} channel`}
              style={trackStyle(info.color)}
            >
              {view === "main" ? (
                <div className="stack-sm">
                  <p className="channel-pop-title">
                    <span className="channel-icon">
                      <ChannelGlyph info={info} size={16} />
                    </span>
                    <span className="type-track channel-name">{track.name}</span>
                  </p>
                  <ChannelFlags track={track} processing={processing} />
                  <div className="channel-pop-actions">
                    <MuteSolo track={track} onCommitTrack={onCommitTrack} />
                    <span className="tech channel-gain-readout">{formatGain(track.gain_db)}</span>
                  </div>
                  <TrackInfo track={track} info={info} />
                  <div className="channel-pop-buttons">
                    {onReference && (
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        onClick={() => {
                          onReference(track);
                          setOpen(false);
                        }}
                      >
                        <Icon name="send" size={14} />
                        Reference in chat
                      </button>
                    )}
                    {onInspect && (
                      <button
                        type="button"
                        className="btn btn-ghost btn-sm"
                        onClick={() => {
                          onInspect(track.id);
                          setOpen(false);
                        }}
                      >
                        <Icon name="sliders" size={14} />
                        {fx === 0 ? "Inspect" : `Inspect · ${fx} effect${fx === 1 ? "" : "s"}`}
                      </button>
                    )}
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      onClick={() => setView("appearance")}
                    >
                      <Icon name="palette" size={14} />
                      Color and emoji
                    </button>
                  </div>
                </div>
              ) : (
                <div className="stack-sm">
                  <IconButton
                    icon="chevron-left"
                    size="sm"
                    label="Back to channel"
                    onClick={() => setView("main")}
                  />
                  <TrackAppearanceEditor
                    projectId={projectId}
                    trackId={track.id}
                    trackName={track.name}
                    info={info}
                  />
                </div>
              )}
            </PopoverPrimitive.Content>
          </PopoverPrimitive.Portal>
        </PopoverPrimitive.Root>
      </div>
    </div>
  );
}

export function ChannelList({
  projectId,
  tracks,
  colorOf,
  selectedId,
  onSelect,
  onCommitTrack,
  variant,
  rowHeight = 88,
  scrollRef,
  onScroll,
  processingIds,
  onReference,
  onInspect,
  onPreviewTrack,
  headerHeight = 28,
  title = "Tracks",
}: ChannelListProps) {
  const { version } = usePlaybackState();
  const live = version.kind === "mix";
  const style = {
    "--channel-row": `${rowHeight}px`,
    "--channel-head": `${headerHeight}px`,
  } as CSSProperties;
  const Row = variant === "studio" ? ChannelRow : ChannelTile;

  return (
    <div className="channel-list" data-variant={variant} data-live={live} style={style}>
      <div className="channel-list-head">
        {variant === "studio" ? (
          <span className="channel-list-title eyebrow">
            {title}
            <span className="tech channel-list-count">{tracks.length}</span>
          </span>
        ) : (
          <span className="visually-hidden">{title}</span>
        )}
        {!live && (
          <Tooltip content={RENDER_NOTE} side={variant === "compact" ? "right" : "top"}>
            <span className="tag tag-neutral channel-render-tag" tabIndex={0}>
              <Icon name="disc" size={12} animation="none" />
              <span className="channel-render-word">Render</span>
              <span className="visually-hidden">. {RENDER_NOTE}</span>
            </span>
          </Tooltip>
        )}
        <MasterActivity />
      </div>
      <div
        className="channel-scroll"
        ref={scrollRef}
        onScroll={onScroll}
        role="list"
        aria-label={title}
        data-lenis-prevent
      >
        {tracks.map((track) => (
          <Row
            key={track.id}
            projectId={projectId}
            track={track}
            info={colorOf(track)}
            selected={track.id === selectedId}
            processing={processingIds?.has(track.id) ?? false}
            live={live}
            onSelect={onSelect}
            onCommitTrack={onCommitTrack}
            onPreviewTrack={onPreviewTrack}
            onReference={onReference}
            onInspect={onInspect}
          />
        ))}
      </div>
    </div>
  );
}
