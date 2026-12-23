import {
  type MouseEvent,
  type PointerEvent,
  type RefObject,
  type UIEvent,
  useEffect,
  useRef,
  useState,
} from "react";
import WaveSurfer from "wavesurfer.js";

import {
  type EngineSnapshot,
  type LoadState,
  type LoopRange,
  MIN_LOOP_SECONDS,
  type PlaybackEngine,
} from "../../audio/engine";
import { usePlaybackController, usePlaybackState } from "../../audio/playback";
import { formatTime } from "../../audio/format";
import { useAnimationFrame } from "../../audio/usePlayback";
import { errorMessage } from "../../api/client";
import type { NamedSection, Track, TrackUpdate, WaveformPeaks } from "../../api/types";
import { usePreferences } from "../../design/preferencesContext";
import { type TrackColorInfo, trackStyle } from "../../design/trackColors";
import { useWaveform } from "../../hooks/useStudio";
import { AudioLines } from "../ui/Feedback";
import { Button, IconButton } from "../ui/Button";
import { Icon } from "../ui/Icon";

export const MIN_ZOOM = 2;
export const MAX_ZOOM = 400;
const TICK_STEPS = [0.1, 0.25, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600];
const BUCKET_LEVELS = [512, 1024, 2048, 4096];

function bucketsFor(widthPx: number): number {
  return BUCKET_LEVELS.find((level) => level >= widthPx / 2) ?? 4096;
}

/** WaveSurfer draws channel 0 above the center line and channel 1 below it. */
function toWaveSurferPeaks(peaks: WaveformPeaks): [number[], number[]] {
  const top = new Array<number>(peaks.buckets).fill(0);
  const bottom = new Array<number>(peaks.buckets).fill(0);
  for (let channel = 0; channel < peaks.channels; channel++) {
    const highs = peaks.max[channel] ?? [];
    const lows = peaks.min[channel] ?? [];
    for (let i = 0; i < peaks.buckets; i++) {
      top[i] = Math.max(top[i]!, Math.abs(highs[i] ?? 0));
      bottom[i] = Math.max(bottom[i]!, Math.abs(lows[i] ?? 0));
    }
  }
  return [top, bottom];
}

function Waveform({
  peaks,
  duration,
  color,
  muted,
}: {
  peaks: WaveformPeaks;
  duration: number;
  /** Track color key; the actual value is read from the CSS tokens. */
  color: string;
  muted: boolean;
}) {
  const { resolvedTheme } = usePreferences();
  const container = useRef<HTMLDivElement | null>(null);
  const instance = useRef<WaveSurfer | null>(null);

  useEffect(() => {
    const element = container.current;
    if (!element) return;
    const wavesurfer = WaveSurfer.create({
      container: element,
      height: "auto",
      peaks: toWaveSurferPeaks(peaks),
      duration,
      cursorWidth: 0,
      interact: false,
      normalize: false,
      fillParent: true,
      hideScrollbar: true,
      autoScroll: false,
      barWidth: 2,
      barGap: 1,
      barRadius: 2,
    });
    instance.current = wavesurfer;
    return () => {
      wavesurfer.destroy();
      instance.current = null;
    };
  }, [peaks, duration]);

  useEffect(() => {
    const element = container.current;
    if (!element || !instance.current) return;
    // Canvas cannot read CSS variables, so resolve the token for the current theme.
    const styles = getComputedStyle(element);
    const value = styles.getPropertyValue(muted ? "--waveform-muted" : "--track").trim();
    instance.current.setOptions({ waveColor: value, progressColor: value });
  }, [color, muted, peaks, duration, resolvedTheme]);

  return <div className="waveform" ref={container} aria-hidden="true" />;
}

function Ruler({ duration, zoom, width }: { duration: number; zoom: number; width: number }) {
  const step = TICK_STEPS.find((candidate) => candidate * zoom >= 64) ?? 600;
  const count = Math.floor(Math.max(duration, width / zoom) / step) + 1;
  return (
    <div className="ruler" aria-hidden="true">
      {Array.from({ length: count }, (_, index) => {
        const seconds = index * step;
        return (
          <span key={index} className="ruler-tick" style={{ left: seconds * zoom }}>
            {formatTime(seconds, step < 1)}
          </span>
        );
      })}
    </div>
  );
}

/** Names of the song's sections above the time marks. The Song panel lists them for editing. */
function SectionMarkers({ sections, zoom }: { sections: NamedSection[]; zoom: number }) {
  return (
    <div className="ruler-sections" aria-hidden="true">
      {sections.map((section, index) => (
        <span
          key={index}
          className="ruler-section"
          data-tone={index % 4}
          title={section.name}
          style={{
            left: section.start_seconds * zoom,
            width: Math.max(2, (section.end_seconds - section.start_seconds) * zoom - 2),
          }}
        >
          {section.name}
        </span>
      ))}
    </div>
  );
}

/** Range of the level line across a lane, in dB. */
const CURVE_TOP = 12;
const CURVE_BOTTOM = -24;

/** The track's level over time as a line across its lane. The section levels are the control. */
function LevelLine({ track, zoom }: { track: Track; zoom: number }) {
  if (track.level_curve.length === 0) return null;
  const end = track.start_offset_seconds + track.duration_seconds;
  const y = (db: number) =>
    ((CURVE_TOP - Math.max(CURVE_BOTTOM, db)) / (CURVE_TOP - CURVE_BOTTOM)) * 100;
  const corners = track.level_curve.map(([seconds, db]) => `${seconds},${y(db)}`);
  const last = track.level_curve.at(-1)!;
  return (
    <svg
      className="level-line"
      style={{ width: end * zoom }}
      viewBox={`0 0 ${end} 100`}
      preserveAspectRatio="none"
      aria-hidden="true"
    >
      <polyline points={[...corners, `${end},${y(last[1])}`].join(" ")} />
    </svg>
  );
}

interface LaneProps {
  projectId: string;
  track: Track;
  colorInfo: TrackColorInfo;
  zoom: number;
  height: number;
  selected: boolean;
  load: { state: LoadState; error?: string } | undefined;
  onSelect: () => void;
  onSeek: (seconds: number) => void;
  onCommit: (changes: TrackUpdate) => void;
  onRemove: () => void;
  onSeparate: () => void;
}

/** Pixels the pointer must move before a press on a clip becomes a drag. */
const DRAG_THRESHOLD = 3;

/**
 * One track lane: the clip with its waveform. Names, mute, solo, and gain live in the
 * channel list to the left, in rows of the same height.
 */
function Lane({
  projectId,
  track,
  colorInfo,
  zoom,
  height,
  selected,
  load,
  onSelect,
  onSeek,
  onCommit,
  onRemove,
  onSeparate,
}: LaneProps) {
  const width = Math.max(1, track.duration_seconds * zoom);
  const waveform = useWaveform(projectId, track.id, bucketsFor(width));
  const [confirming, setConfirming] = useState(false);
  const clip = useRef<HTMLDivElement | null>(null);
  const drag = useRef<{ x: number; offset: number; moved: boolean; pointer: number } | null>(null);
  const suppressClick = useRef(false);

  function seekFrom(event: MouseEvent<HTMLDivElement>) {
    if (suppressClick.current) {
      suppressClick.current = false;
      return;
    }
    const rect = event.currentTarget.getBoundingClientRect();
    onSelect();
    onSeek((event.clientX - rect.left) / zoom);
  }

  // Drag a clip sideways to move its start offset. The clip follows the pointer directly
  // (no animation); the new offset is saved once, on release.
  function onPointerDown(event: PointerEvent<HTMLDivElement>) {
    if (event.button !== 0) return;
    drag.current = {
      x: event.clientX,
      offset: track.start_offset_seconds,
      moved: false,
      pointer: event.pointerId,
    };
  }

  function onPointerMove(event: PointerEvent<HTMLDivElement>) {
    const state = drag.current;
    if (!state || state.pointer !== event.pointerId) return;
    const dx = event.clientX - state.x;
    if (!state.moved && Math.abs(dx) < DRAG_THRESHOLD) return;
    if (!state.moved) {
      state.moved = true;
      event.currentTarget.setPointerCapture(event.pointerId);
      onSelect();
    }
    const offset = Math.max(0, state.offset + dx / zoom);
    if (clip.current) clip.current.style.left = `${offset * zoom}px`;
  }

  function onPointerUp(event: PointerEvent<HTMLDivElement>) {
    const state = drag.current;
    drag.current = null;
    if (!state || !state.moved) return;
    suppressClick.current = true;
    const offset =
      Math.round(Math.max(0, state.offset + (event.clientX - state.x) / zoom) * 1000) / 1000;
    if (offset !== track.start_offset_seconds) onCommit({ start_offset_seconds: offset });
    else if (clip.current) clip.current.style.left = `${track.start_offset_seconds * zoom}px`;
  }

  function onPointerCancel() {
    drag.current = null;
    if (clip.current) clip.current.style.left = `${track.start_offset_seconds * zoom}px`;
  }

  return (
    <div
      className="lane-row"
      data-selected={selected}
      data-muted={track.mute}
      style={{ ...trackStyle(colorInfo.color), height }}
    >
      <div className="lane-overlay">
        {load?.state === "loading" && (
          <span className="lane-status">
            <AudioLines size={12} /> Loading audio
          </span>
        )}
        {load?.state === "error" && (
          <span className="lane-status lane-status-error" role="alert">
            <Icon name="error" size={12} /> Cannot play: {load.error}
          </span>
        )}
        {selected && (
          <div className="lane-tools">
            <label className="lane-offset">
              Start
              <input
                type="number"
                step="0.001"
                min="0"
                className="tech"
                defaultValue={track.start_offset_seconds}
                key={track.start_offset_seconds}
                aria-label={`Start offset of ${track.name} in seconds`}
                onBlur={(event) => {
                  const value = Number(event.target.value);
                  if (Number.isFinite(value) && value !== track.start_offset_seconds) {
                    onCommit({ start_offset_seconds: value });
                  }
                }}
                onKeyDown={(event) => {
                  if (event.key === "Enter") event.currentTarget.blur();
                }}
              />
              s
            </label>
            <IconButton
              icon="mic"
              size="sm"
              label={`Separate vocals of ${track.name}`}
              onClick={onSeparate}
            />
            {confirming ? (
              <>
                <Button size="sm" variant="danger" onClick={onRemove}>
                  Remove
                </Button>
                <Button size="sm" variant="ghost" onClick={() => setConfirming(false)}>
                  Keep
                </Button>
              </>
            ) : (
              <IconButton
                icon="trash"
                size="sm"
                variant="ghost-danger"
                label={`Remove ${track.name}`}
                onClick={() => setConfirming(true)}
              />
            )}
          </div>
        )}
      </div>
      <div className="lane" onClick={seekFrom}>
        <div
          ref={clip}
          className="clip"
          style={{ left: track.start_offset_seconds * zoom, width }}
          title={`${track.name}: ${formatTime(track.duration_seconds)}. Drag to move.`}
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={onPointerUp}
          onPointerCancel={onPointerCancel}
        >
          <span className="clip-label">
            {colorInfo.emoji && (
              <span className="clip-emoji" aria-hidden="true">
                {colorInfo.emoji}
              </span>
            )}
            {track.name}
          </span>
          {waveform.isPending && (
            <div className="clip-placeholder">
              <AudioLines size={12} /> Loading waveform
            </div>
          )}
          {waveform.isError && (
            <div className="clip-placeholder clip-error" role="alert">
              {errorMessage(waveform.error)}
            </div>
          )}
          {waveform.data && (
            <Waveform
              peaks={waveform.data}
              duration={track.duration_seconds}
              color={colorInfo.color}
              muted={track.mute}
            />
          )}
        </div>
        <LevelLine track={track} zoom={zoom} />
      </div>
    </div>
  );
}

/** Zoom controls for the timeline panel header. */
export function TimelineZoom({
  zoom,
  duration,
  onZoom,
  getViewportWidth,
}: {
  zoom: number;
  duration: number;
  onZoom: (zoom: number) => void;
  /** Width in px of the visible lane area, for Fit. */
  getViewportWidth: () => number;
}) {
  function fit() {
    if (duration <= 0) return;
    const available = getViewportWidth() - 48;
    onZoom(Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, available / duration)));
  }
  return (
    <div className="zoom" role="group" aria-label="Zoom">
      <IconButton
        icon="zoom-out"
        size="sm"
        label="Zoom out"
        disabled={zoom <= MIN_ZOOM}
        onClick={() => onZoom(Math.max(MIN_ZOOM, zoom / 1.5))}
      />
      <Button size="sm" variant="ghost" icon="maximize" disabled={duration <= 0} onClick={fit}>
        Fit
      </Button>
      <IconButton
        icon="zoom-in"
        size="sm"
        label="Zoom in"
        disabled={zoom >= MAX_ZOOM}
        onClick={() => onZoom(Math.min(MAX_ZOOM, zoom * 1.5))}
      />
    </div>
  );
}

interface TimelineProps {
  projectId: string;
  tracks: Track[];
  sections: NamedSection[];
  colorOf: (track: Track) => TrackColorInfo;
  engine: PlaybackEngine;
  snapshot: EngineSnapshot;
  zoom: number;
  selectedId: number | undefined;
  /** Lane height in px, the same as the channel list rows. */
  rowHeight: number;
  /** Ruler height in px, the same as the channel list header. */
  rulerHeight: number;
  /** The scroll container, shared with the channel list for vertical scroll sync. */
  scrollRef: RefObject<HTMLDivElement | null>;
  onScroll?: (event: UIEvent<HTMLDivElement>) => void;
  onSelect: (id: number) => void;
  onCommitTrack: (id: number, changes: TrackUpdate) => void;
  onRemoveTrack: (id: number) => void;
  /** Ask to split a track into vocals and instrumental. */
  onSeparateTrack: (id: number) => void;
}

/** Ruler, lanes, and playhead. Lanes line up with the channel list rows. */
export function Timeline({
  projectId,
  tracks,
  sections,
  colorOf,
  engine,
  snapshot,
  zoom,
  selectedId,
  rowHeight,
  rulerHeight,
  scrollRef,
  onScroll,
  onSelect,
  onCommitTrack,
  onRemoveTrack,
  onSeparateTrack,
}: TimelineProps) {
  const playhead = useRef<HTMLDivElement | null>(null);
  const [visibleWidth, setVisibleWidth] = useState(800);
  const duration = snapshot.duration;
  const contentWidth = Math.max(duration * zoom + 48, visibleWidth);

  // Panel resizes fire many observer callbacks: re-render at most once per frame.
  useEffect(() => {
    const element = scrollRef.current;
    if (!element) return;
    let frame = 0;
    const observer = new ResizeObserver(() => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => setVisibleWidth(element.clientWidth));
    });
    observer.observe(element);
    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
    };
  }, [scrollRef]);

  // Move the playhead every frame (seeking while stopped moves it too), and keep it in
  // view while playing.
  useAnimationFrame(() => {
    const x = engine.position * zoom;
    if (playhead.current) playhead.current.style.transform = `translateX(${x}px)`;
    const element = scrollRef.current;
    if (element && snapshot.playing) {
      const viewStart = element.scrollLeft;
      const viewEnd = viewStart + element.clientWidth;
      if (x < viewStart || x > viewEnd - 24) element.scrollLeft = Math.max(0, x - 48);
    }
  });

  // Press on the ruler to seek; drag across it to loop that part.
  const controller = usePlaybackController();
  const { loop, loopRange } = usePlaybackState();
  const rulerPress = useRef<{ x: number; at: number } | null>(null);
  const [marking, setMarking] = useState<LoopRange | null>(null);

  function rulerSeconds(event: PointerEvent<HTMLDivElement>) {
    const rect = event.currentTarget.getBoundingClientRect();
    return Math.min(duration, Math.max(0, (event.clientX - rect.left) / zoom));
  }

  function onRulerDown(event: PointerEvent<HTMLDivElement>) {
    if (event.button !== 0) return;
    rulerPress.current = { x: event.clientX, at: rulerSeconds(event) };
    event.currentTarget.setPointerCapture(event.pointerId);
  }

  function onRulerMove(event: PointerEvent<HTMLDivElement>) {
    const press = rulerPress.current;
    if (!press || (!marking && Math.abs(event.clientX - press.x) < DRAG_THRESHOLD)) return;
    const at = rulerSeconds(event);
    setMarking({ start: Math.min(press.at, at), end: Math.max(press.at, at) });
  }

  function onRulerUp(event: PointerEvent<HTMLDivElement>) {
    const press = rulerPress.current;
    rulerPress.current = null;
    setMarking(null);
    if (!press) return;
    if (!marking) engine.seek(rulerSeconds(event));
    else if (marking.end - marking.start >= MIN_LOOP_SECONDS) controller.setLoopRange(marking);
  }

  const shownLoop = marking ?? loopRange;

  return (
    <div className="timeline-scroll" ref={scrollRef} onScroll={onScroll} data-lenis-prevent>
      <div className="timeline-grid" style={{ width: contentWidth }}>
        <div className="lane-row ruler-row" style={{ height: rulerHeight }}>
          <div
            className="lane ruler-lane"
            title="Click to move the playhead. Drag to loop a section."
            onPointerDown={onRulerDown}
            onPointerMove={onRulerMove}
            onPointerUp={onRulerUp}
            onPointerCancel={() => {
              rulerPress.current = null;
              setMarking(null);
            }}
          >
            {shownLoop && (
              <span
                className="ruler-loop"
                data-off={(!marking && !loop) || undefined}
                style={{
                  left: shownLoop.start * zoom,
                  width: (shownLoop.end - shownLoop.start) * zoom,
                }}
                aria-hidden="true"
              />
            )}
            {sections.length > 0 && <SectionMarkers sections={sections} zoom={zoom} />}
            <Ruler duration={duration} zoom={zoom} width={contentWidth} />
          </div>
        </div>
        {tracks.map((track) => (
          <Lane
            key={track.id}
            projectId={projectId}
            track={track}
            colorInfo={colorOf(track)}
            zoom={zoom}
            height={rowHeight}
            selected={track.id === selectedId}
            load={snapshot.loads.get(track.id)}
            onSelect={() => onSelect(track.id)}
            onSeek={(seconds) => engine.seek(seconds)}
            onCommit={(changes) => onCommitTrack(track.id, changes)}
            onRemove={() => onRemoveTrack(track.id)}
            onSeparate={() => onSeparateTrack(track.id)}
          />
        ))}
        <div className="playhead-track" aria-hidden="true">
          <div className="playhead" ref={playhead} />
        </div>
      </div>
    </div>
  );
}
