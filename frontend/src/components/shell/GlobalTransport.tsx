import {
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent,
  type ReactNode,
  useCallback,
  useEffect,
  useMemo,
  useRef,
} from "react";
import { Link } from "react-router";

import type { Render } from "../../api/types";
import type { PlaybackEngine } from "../../audio/engine";
import { formatTime } from "../../audio/format";
import {
  isPlayableRender,
  type PlaybackSession,
  type PlaybackVersion,
  useEngineSnapshot,
  usePlaybackController,
  usePlaybackState,
} from "../../audio/playback";
import { useAnimationFrame } from "../../audio/usePlayback";
import { useRenders } from "../../hooks/useStudio";
import { ProjectArtwork } from "../projects/ProjectArtwork";
import { IconButton } from "../ui/Button";
import { Slider } from "../ui/Controls";
import { Icon } from "../ui/Icon";
import { LoopMenu } from "./LoopMenu";
import { LevelHistory } from "./LevelHistory";

const SEEK_STEP = 5;

/** Keep the position readouts fresh while paused (seeks from the studio) without a frame loop. */
function usePositionTicker(update: () => void, playing: boolean, enabled: boolean) {
  useAnimationFrame(update, enabled && playing);
  useEffect(() => {
    if (!enabled || playing) return;
    const timer = window.setInterval(update, 250);
    return () => window.clearInterval(timer);
  }, [enabled, playing, update]);
}

function SeekBar({
  engine,
  duration,
  playing,
  enabled,
}: {
  engine: PlaybackEngine;
  duration: number;
  playing: boolean;
  enabled: boolean;
}) {
  const bar = useRef<HTMLDivElement | null>(null);
  const fill = useRef<HTMLSpanElement | null>(null);
  const thumb = useRef<HTMLSpanElement | null>(null);
  const current = useRef<HTMLSpanElement | null>(null);
  const lastSecond = useRef(-1);
  const dragging = useRef(false);

  const update = useCallback(() => {
    const position = enabled ? engine.position : 0;
    const ratio = duration > 0 ? Math.min(1, position / duration) : 0;
    const percent = `${(ratio * 100).toFixed(3)}%`;
    if (fill.current) fill.current.style.width = percent;
    if (thumb.current) thumb.current.style.left = percent;
    const second = Math.floor(position);
    if (second !== lastSecond.current) {
      lastSecond.current = second;
      if (current.current) current.current.textContent = formatTime(position, false);
      bar.current?.setAttribute("aria-valuenow", String(second));
      bar.current?.setAttribute(
        "aria-valuetext",
        `${formatTime(position, false)} of ${formatTime(duration, false)}`,
      );
    }
  }, [engine, duration, enabled]);

  usePositionTicker(update, playing, enabled);

  function seek(seconds: number) {
    engine.seek(Math.min(duration, Math.max(0, seconds)));
    update();
  }

  function seekTo(clientX: number) {
    const element = bar.current;
    if (!element || duration <= 0) return;
    const rect = element.getBoundingClientRect();
    seek(((clientX - rect.left) / rect.width) * duration);
  }

  function onKeyDown(event: ReactKeyboardEvent<HTMLDivElement>) {
    const position = engine.position;
    let next: number | null = null;
    if (event.key === "ArrowRight" || event.key === "ArrowUp") next = position + SEEK_STEP;
    else if (event.key === "ArrowLeft" || event.key === "ArrowDown") next = position - SEEK_STEP;
    else if (event.key === "PageUp") next = position + SEEK_STEP * 6;
    else if (event.key === "PageDown") next = position - SEEK_STEP * 6;
    else if (event.key === "Home") next = 0;
    else if (event.key === "End") next = duration;
    if (next === null) return;
    event.preventDefault();
    seek(next);
  }

  const usable = enabled && duration > 0;
  return (
    <div className="gt-timeline">
      <span className="gt-time tech">
        <span className="visually-hidden">Position </span>
        <span ref={current}>0:00</span>
      </span>
      <div
        ref={bar}
        className="gt-seek"
        role="slider"
        tabIndex={usable ? 0 : -1}
        aria-label="Playback position"
        aria-valuemin={0}
        aria-valuemax={Math.floor(duration)}
        aria-valuenow={0}
        aria-disabled={!usable || undefined}
        onPointerDown={(event: PointerEvent<HTMLDivElement>) => {
          if (!usable) return;
          dragging.current = true;
          event.currentTarget.setPointerCapture(event.pointerId);
          seekTo(event.clientX);
        }}
        onPointerMove={(event) => {
          if (dragging.current) seekTo(event.clientX);
        }}
        onPointerUp={() => (dragging.current = false)}
        onPointerCancel={() => (dragging.current = false)}
        onKeyDown={onKeyDown}
      >
        <span className="gt-seek-track">
          <span className="gt-seek-fill" ref={fill} />
        </span>
        <span className="gt-seek-thumb" ref={thumb} />
      </div>
      <span className="gt-time tech">
        <span className="visually-hidden">Duration </span>
        {formatTime(enabled ? duration : 0, false)}
      </span>
    </div>
  );
}

function renderLabel(render: Render): string {
  const kind = render.kind === "export" ? "Export" : "Preview";
  const time = new Date(render.finished_at ?? render.created_at).toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
  });
  return `${kind} · ${time}`;
}

function toVersion(render: Render): PlaybackVersion {
  return {
    kind: "render",
    renderId: render.id,
    label: renderLabel(render),
    duration: render.analysis?.duration_seconds ?? render.duration_seconds ?? 0,
    offset: render.start_seconds,
  };
}

function labelOf(version: PlaybackVersion): string {
  return version.kind === "render" ? version.label : "Live mix";
}

function sameVersion(a: PlaybackVersion, b: PlaybackVersion) {
  return a.kind === "mix" ? b.kind === "mix" : b.kind === "render" && a.renderId === b.renderId;
}

/** A/B and previous/next across the live mix and every finished render of the session. */
function VersionControls({
  session,
  version,
}: {
  session: PlaybackSession;
  version: PlaybackVersion;
}) {
  const controller = usePlaybackController();
  const renders = useRenders(session.projectId, session.sessionId);
  const versions = useMemo<PlaybackVersion[]>(() => {
    const done = (renders.data ?? [])
      .filter(isPlayableRender)
      .sort((a, b) => b.created_at.localeCompare(a.created_at));
    return [{ kind: "mix" }, ...done.map(toVersion)];
  }, [renders.data]);
  const index = Math.max(
    0,
    versions.findIndex((candidate) => sameVersion(candidate, version)),
  );
  const latest = versions[1];
  const hasRenders = latest !== undefined;

  return (
    <div className="gt-versions" role="group" aria-label="Versions">
      <IconButton
        icon="skip-back"
        size="sm"
        label="Previous version"
        disabled={index <= 0}
        onClick={() => controller.setVersion(versions[index - 1]!)}
      />
      <button
        type="button"
        className="gt-ab"
        aria-pressed={version.kind === "render"}
        disabled={!hasRenders}
        title={
          hasRenders
            ? "Switch between the live mix and the latest render, keeping the position"
            : "Render a preview or export to compare versions"
        }
        onClick={() => controller.setVersion(version.kind === "render" ? versions[0]! : latest!)}
      >
        <span data-on={version.kind === "mix" || undefined}>A</span>
        <span data-on={version.kind === "render" || undefined}>B</span>
        <span className="visually-hidden">
          {version.kind === "render"
            ? "Playing a render. Switch to the live mix"
            : "Playing the live mix. Switch to the latest render"}
        </span>
      </button>
      <IconButton
        icon="skip-forward"
        size="sm"
        label="Next version"
        disabled={index >= versions.length - 1}
        onClick={() => controller.setVersion(versions[index + 1]!)}
      />
    </div>
  );
}

function Volume({ volume }: { volume: number }) {
  const controller = usePlaybackController();
  const lastAudible = useRef(volume > 0 ? volume : 1);
  useEffect(() => {
    if (volume > 0) lastAudible.current = volume;
  }, [volume]);
  const muted = volume === 0;
  return (
    <div className="gt-volume">
      <IconButton
        icon={muted ? "volume-off" : "volume"}
        size="sm"
        label={muted ? "Unmute listening volume" : "Mute listening volume"}
        aria-pressed={muted}
        onClick={() => controller.setVolume(muted ? lastAudible.current : 0)}
      />
      <Slider
        label="Listening volume (this device only, the mix is unchanged)"
        value={volume}
        min={0}
        max={1}
        step={0.01}
        defaultValue={1}
        format={(value) => `${Math.round(value * 100)}%`}
        onPreview={(value) => controller.setVolume(value)}
        onCommit={(value) => controller.setVolume(value)}
      />
    </div>
  );
}

function isInteractive(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  if (target.isContentEditable) return true;
  return (
    target.closest(
      "input, textarea, select, button, a[href], [contenteditable], [role='slider'], [role='button'], [role='checkbox'], [role='switch'], [role='tab'], [role='menuitem'], [role='option'], [role='radio'], [role='textbox'], [role='combobox']",
    ) !== null
  );
}

/**
 * Space plays and pauses on every page, unless a control has focus or a dialog is open.
 * It listens in the capture phase and stops the event, so it is the only Space handler.
 */
function useSpaceShortcut(enabled: boolean) {
  const controller = usePlaybackController();
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (
        event.code !== "Space" ||
        event.repeat ||
        event.altKey ||
        event.ctrlKey ||
        event.metaKey
      ) {
        return;
      }
      if (!enabled || isInteractive(event.target)) return;
      if (document.querySelector("[role='dialog'], [role='alertdialog'], [role='menu']")) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      controller.toggle();
    }
    window.addEventListener("keydown", onKey, { capture: true });
    return () => window.removeEventListener("keydown", onKey, { capture: true });
  }, [controller, enabled]);
}

/**
 * The persistent player at the bottom of every page. It reads the one shared playback
 * controller, so navigating never restarts or interrupts what plays.
 */
export function GlobalTransport({ leading }: { leading?: ReactNode }) {
  const controller = usePlaybackController();
  const { engine } = controller;
  const { session, version, pending, versionError, loop, loopRange, volume, canPlay } =
    usePlaybackState();
  const { playing, duration } = useEngineSnapshot();
  useSpaceShortcut(canPlay);

  const versionLabel = labelOf(version);

  return (
    <section className="global-transport" aria-label="Player" data-playing={playing || undefined}>
      {leading}
      <div className="gt-now">
        {session ? (
          <>
            <Link
              to={`/studio/${session.projectId}`}
              className="gt-art"
              aria-label={`Open ${session.projectName} in the studio`}
            >
              <ProjectArtwork id={session.projectId} size="thumb" />
            </Link>
            <div className="gt-meta">
              <Link to={`/studio/${session.projectId}`} className="gt-title">
                {session.projectName}
              </Link>
              <span className="gt-sub">
                {session.sessionName}
                <span className="gt-version" data-kind={version.kind}>
                  <Icon name={version.kind === "render" ? "file-audio" : "activity"} size={12} />
                  {pending ? `Loading ${labelOf(pending)}` : versionLabel}
                </span>
                {versionError && (
                  <span className="gt-version-error" role="alert">
                    {versionError}
                  </span>
                )}
              </span>
            </div>
          </>
        ) : (
          <p className="gt-empty">
            <Icon name="headphones" size={18} />
            <span>
              Pick a project to play
              <span className="gt-empty-hint"> · Space plays and pauses</span>
            </span>
          </p>
        )}
      </div>

      <div className="gt-center">
        <div className="gt-buttons">
          <IconButton
            icon="repeat"
            size="sm"
            label={
              !loop
                ? "Loop off"
                : loopRange
                  ? `Looping ${formatTime(loopRange.start, false)} to ${formatTime(loopRange.end, false)}`
                  : "Loop on"
            }
            aria-pressed={loop}
            disabled={!canPlay}
            className="gt-loop"
            onClick={() => controller.setLoop(!loop)}
          />
          <LoopMenu duration={duration} disabled={!canPlay} />
          <button
            type="button"
            className="gt-play"
            aria-label={playing ? "Pause" : "Play"}
            aria-keyshortcuts="Space"
            disabled={!canPlay}
            onClick={() => controller.toggle()}
          >
            <Icon name={playing ? "pause" : "play"} size={18} />
          </button>
          {session ? (
            <VersionControls session={session} version={version} />
          ) : (
            <span className="gt-versions-placeholder" />
          )}
        </div>
        <SeekBar engine={engine} duration={duration} playing={playing} enabled={canPlay} />
      </div>

      <div className="gt-right">
        <LevelHistory engine={engine} playing={playing} />
        <Volume volume={volume} />
      </div>
      <p className="visually-hidden" role="status">
        {session
          ? `${playing ? "Playing" : "Paused"}: ${session.projectName}, ${versionLabel}`
          : ""}
      </p>
    </section>
  );
}
