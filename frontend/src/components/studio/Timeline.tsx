import { type MouseEvent, useEffect, useRef, useState } from "react";
import WaveSurfer from "wavesurfer.js";

import type { EngineSnapshot, LoadState, PlaybackEngine } from "../../audio/engine";
import { formatTime } from "../../audio/format";
import { useAnimationFrame } from "../../audio/usePlayback";
import { errorMessage } from "../../api/client";
import type { Track, TrackUpdate, WaveformPeaks } from "../../api/types";
import { useWaveform } from "../../hooks/useStudio";

export const HEADER_WIDTH = 196;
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
  selected,
  muted,
}: {
  peaks: WaveformPeaks;
  duration: number;
  selected: boolean;
  muted: boolean;
}) {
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
    const styles = getComputedStyle(element);
    const color = styles
      .getPropertyValue(muted ? "--wave-muted" : selected ? "--wave-selected" : "--wave")
      .trim();
    instance.current.setOptions({ waveColor: color, progressColor: color });
  }, [selected, muted, peaks, duration]);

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

interface LaneProps {
  projectId: string;
  track: Track;
  zoom: number;
  selected: boolean;
  load: { state: LoadState; error?: string } | undefined;
  onSelect: () => void;
  onSeek: (seconds: number) => void;
  onCommit: (changes: TrackUpdate) => void;
  onRemove: () => void;
}

function Lane({
  projectId,
  track,
  zoom,
  selected,
  load,
  onSelect,
  onSeek,
  onCommit,
  onRemove,
}: LaneProps) {
  const width = Math.max(1, track.duration_seconds * zoom);
  const waveform = useWaveform(projectId, track.id, bucketsFor(width));
  const [confirming, setConfirming] = useState(false);

  function seekFrom(event: MouseEvent<HTMLDivElement>) {
    const rect = event.currentTarget.getBoundingClientRect();
    onSelect();
    onSeek((event.clientX - rect.left) / zoom);
  }

  return (
    <div className="lane-row" data-selected={selected} data-muted={track.mute}>
      <div className="lane-head">
        <button
          type="button"
          className="lane-name"
          aria-pressed={selected}
          onClick={onSelect}
          title={track.source_filename}
        >
          {track.name}
        </button>
        <span className="lane-meta">
          {track.role ? `${track.role} · ` : ""}
          {track.sample_rate / 1000} kHz · {track.channels === 1 ? "mono" : `${track.channels} ch`}
        </span>
        {load?.state === "loading" && (
          <span className="lane-status">
            <span className="spinner spinner-tiny" aria-hidden="true" /> Loading audio
          </span>
        )}
        {load?.state === "error" && (
          <span className="lane-status lane-status-error" role="alert">
            Cannot play: {load.error}
          </span>
        )}
        {selected && (
          <div className="lane-tools">
            <label className="lane-offset">
              Start
              <input
                type="number"
                step="0.001"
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
            {confirming ? (
              <>
                <button type="button" className="btn btn-small btn-danger" onClick={onRemove}>
                  Remove
                </button>
                <button
                  type="button"
                  className="btn btn-small"
                  onClick={() => setConfirming(false)}
                >
                  Keep
                </button>
              </>
            ) : (
              <button
                type="button"
                className="btn btn-small btn-ghost-danger"
                aria-label={`Remove ${track.name}`}
                onClick={() => setConfirming(true)}
              >
                Remove
              </button>
            )}
          </div>
        )}
      </div>
      <div className="lane" onClick={seekFrom}>
        <div
          className="clip"
          style={{ left: track.start_offset_seconds * zoom, width }}
          title={`${track.name}: ${formatTime(track.duration_seconds)}`}
        >
          {waveform.isPending && <div className="clip-placeholder">Loading waveform</div>}
          {waveform.isError && (
            <div className="clip-placeholder clip-error" role="alert">
              {errorMessage(waveform.error)}
            </div>
          )}
          {waveform.data && (
            <Waveform
              peaks={waveform.data}
              duration={track.duration_seconds}
              selected={selected}
              muted={track.mute}
            />
          )}
        </div>
      </div>
    </div>
  );
}

interface TimelineProps {
  projectId: string;
  tracks: Track[];
  engine: PlaybackEngine;
  snapshot: EngineSnapshot;
  zoom: number;
  selectedId: number | undefined;
  onZoom: (zoom: number) => void;
  onSelect: (id: number) => void;
  onCommitTrack: (id: number, changes: TrackUpdate) => void;
  onRemoveTrack: (id: number) => void;
}

export function Timeline({
  projectId,
  tracks,
  engine,
  snapshot,
  zoom,
  selectedId,
  onZoom,
  onSelect,
  onCommitTrack,
  onRemoveTrack,
}: TimelineProps) {
  const scroller = useRef<HTMLDivElement | null>(null);
  const playhead = useRef<HTMLDivElement | null>(null);
  const [visibleWidth, setVisibleWidth] = useState(800);
  const duration = snapshot.duration;
  const contentWidth = Math.max(duration * zoom + 48, visibleWidth - HEADER_WIDTH);

  useEffect(() => {
    const element = scroller.current;
    if (!element) return;
    const observer = new ResizeObserver(() => setVisibleWidth(element.clientWidth));
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  // Move the playhead every frame (seeking while stopped moves it too), and keep it in
  // view while playing.
  useAnimationFrame(() => {
    const x = engine.position * zoom;
    if (playhead.current) playhead.current.style.transform = `translateX(${x}px)`;
    const element = scroller.current;
    if (element && snapshot.playing) {
      const viewStart = element.scrollLeft;
      const viewEnd = viewStart + element.clientWidth - HEADER_WIDTH;
      if (x < viewStart || x > viewEnd - 24) element.scrollLeft = Math.max(0, x - 48);
    }
  });

  function fit() {
    if (duration <= 0) return;
    const available = (scroller.current?.clientWidth ?? visibleWidth) - HEADER_WIDTH - 48;
    onZoom(Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, available / duration)));
  }

  function seekOnRuler(event: MouseEvent<HTMLDivElement>) {
    const rect = event.currentTarget.getBoundingClientRect();
    engine.seek((event.clientX - rect.left) / zoom);
  }

  return (
    <section className="panel timeline" aria-labelledby="timeline-heading">
      <header className="panel-header">
        <h2 id="timeline-heading" className="panel-title">
          Tracks <span className="panel-count">{tracks.length}</span>
        </h2>
        <div className="zoom" role="group" aria-label="Zoom">
          <button
            type="button"
            className="btn btn-small btn-icon"
            aria-label="Zoom out"
            disabled={zoom <= MIN_ZOOM}
            onClick={() => onZoom(Math.max(MIN_ZOOM, zoom / 1.5))}
          >
            −
          </button>
          <button type="button" className="btn btn-small" onClick={fit}>
            Fit
          </button>
          <button
            type="button"
            className="btn btn-small btn-icon"
            aria-label="Zoom in"
            disabled={zoom >= MAX_ZOOM}
            onClick={() => onZoom(Math.min(MAX_ZOOM, zoom * 1.5))}
          >
            +
          </button>
        </div>
      </header>
      <div className="timeline-scroll" ref={scroller}>
        <div className="timeline-grid" style={{ width: HEADER_WIDTH + contentWidth }}>
          <div className="lane-row ruler-row">
            <div className="lane-head lane-head-ruler">{formatTime(duration, false)}</div>
            <div className="lane ruler-lane" onClick={seekOnRuler}>
              <Ruler duration={duration} zoom={zoom} width={contentWidth} />
            </div>
          </div>
          {tracks.map((track) => (
            <Lane
              key={track.id}
              projectId={projectId}
              track={track}
              zoom={zoom}
              selected={track.id === selectedId}
              load={snapshot.loads.get(track.id)}
              onSelect={() => onSelect(track.id)}
              onSeek={(seconds) => engine.seek(seconds)}
              onCommit={(changes) => onCommitTrack(track.id, changes)}
              onRemove={() => onRemoveTrack(track.id)}
            />
          ))}
          <div className="playhead-track" style={{ left: HEADER_WIDTH }} aria-hidden="true">
            <div className="playhead" ref={playhead} />
          </div>
        </div>
      </div>
    </section>
  );
}
