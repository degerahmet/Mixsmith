import { type KeyboardEvent, type PointerEvent, useCallback, useRef } from "react";

import { errorMessage } from "../../api/client";
import { waveformPath } from "../../api/mastering";
import type { Mastering, MasteringCandidate } from "../../api/masteringTypes";
import { formatTime } from "../../audio/format";
import type { PlaybackController } from "../../audio/playback";
import { useEngineSnapshot } from "../../audio/playback";
import { usePositionTicker } from "../../audio/usePlayback";
import { useMasterWaveform } from "../../hooks/useMastering";
import { Button } from "../ui/Button";
import { Switch } from "../ui/Controls";
import { AudioLines } from "../ui/Feedback";
import { Icon } from "../ui/Icon";
import { type MasterSide, SIDE_LABELS, type SideInfo } from "./compare";
import { PeaksCanvas } from "./PeaksCanvas";

interface MasterWaveformsProps {
  projectId: string;
  item: Mastering;
  candidate: MasteringCandidate | null;
  sides: SideInfo[];
  duration: number;
  controller: PlaybackController;
  /** The side being heard, or null while something else is loaded in the player. */
  active: MasterSide | null;
  onListen: (side: MasterSide) => void;
  matched: boolean;
  onMatchedChange: (matched: boolean) => void;
  trims: Partial<Record<MasterSide, number>> | null;
}

/** The comparison: one lane per side on a shared timeline, and the switch between them. */
export function MasterWaveforms({
  projectId,
  item,
  candidate,
  sides,
  duration,
  controller,
  active,
  onListen,
  matched,
  onMatchedChange,
  trims,
}: MasterWaveformsProps) {
  const { playing, loads } = useEngineSnapshot();
  const { engine } = controller;
  const playhead = useRef<HTMLDivElement>(null);
  const clock = useRef<HTMLSpanElement>(null);
  const seeker = useRef<HTMLDivElement>(null);

  const update = useCallback(() => {
    const position = active === null ? 0 : engine.position;
    const part = duration > 0 ? Math.min(1, position / duration) : 0;
    if (playhead.current) playhead.current.style.left = `${part * 100}%`;
    if (clock.current) clock.current.textContent = formatTime(position, false);
    seeker.current?.setAttribute("aria-valuenow", position.toFixed(1));
    seeker.current?.setAttribute("aria-valuetext", formatTime(position, false));
  }, [active, duration, engine]);
  usePositionTicker(update, playing, true);

  function seek(seconds: number) {
    if (active === null) onListen(sides.at(-1)?.side ?? "source");
    engine.seek(Math.min(duration, Math.max(0, seconds)));
  }

  function onPointer(event: PointerEvent<HTMLDivElement>) {
    if (event.type === "pointermove" && event.buttons !== 1) return;
    const box = event.currentTarget.getBoundingClientRect();
    seek(((event.clientX - box.left) / box.width) * duration);
  }

  function onKey(event: KeyboardEvent) {
    const position = engine.position;
    const step = event.shiftKey ? 10 : 1;
    const target = {
      ArrowLeft: position - step,
      ArrowRight: position + step,
      Home: 0,
      End: duration,
    }[event.key];
    if (target === undefined) return;
    event.preventDefault();
    seek(target);
  }

  const quieter = trims ? Math.min(0, ...Object.values(trims)) : 0;
  const matchHint = !trims
    ? sides.length < 2
      ? "Render a master to compare it with the original."
      : "Needs a measured loudness on every side."
    : quieter > -0.05
      ? "The versions already have the same loudness."
      : `Louder versions play up to ${(-quieter).toFixed(1)} dB lower, so you compare the sound, not the level. Files stay unchanged.`;

  return (
    <div className="mw-compare" data-lenis-prevent>
      <div className="mw-compare-bar">
        <Button
          variant="primary"
          icon={playing && active ? "pause" : "play"}
          disabled={sides.length === 0}
          onClick={() => {
            if (playing && active) return engine.pause();
            if (active === null) onListen(sides.at(-1)!.side);
            void engine.play();
          }}
        >
          {playing && active ? "Pause" : "Play"}
        </Button>
        <span className="mw-clock tech">
          <span ref={clock}>0:00</span> / {formatTime(duration, false)}
        </span>
        <Switch
          label="Match loudness"
          description={matchHint}
          checked={matched && trims !== null}
          disabled={trims === null}
          onCheckedChange={onMatchedChange}
        />
      </div>
      <div className="mw-lanes">
        <div className="mw-lane-heads" role="group" aria-label="Listen to">
          {sides.map(({ side, playback, report }) => {
            const load = loads.get(controller.comparisonChannel(playback.url) ?? 0);
            return (
              <button
                key={side}
                type="button"
                className="mw-lane-head"
                data-tone={side}
                aria-pressed={active === side}
                onClick={() => onListen(side)}
              >
                <span className="mw-lane-name">
                  <span className="mw-dot" aria-hidden="true" />
                  {SIDE_LABELS[side]}
                  {active === side && <Icon name="headphones" size={14} />}
                </span>
                <span className="mw-lane-meta tech">
                  {load?.state === "error"
                    ? "Could not load"
                    : load?.state === "loading"
                      ? "Loading audio"
                      : `${report?.base.loudness.integrated_lufs?.toFixed(1) ?? "n/a"} LUFS`}
                </span>
              </button>
            );
          })}
        </div>
        <div
          ref={seeker}
          className="mw-lane-area"
          role="slider"
          tabIndex={0}
          aria-label="Playback position"
          aria-valuemin={0}
          aria-valuemax={duration}
          aria-valuenow={0}
          onPointerDown={onPointer}
          onPointerMove={onPointer}
          onKeyDown={onKey}
        >
          {sides.map(({ side, playback }) => (
            <div key={side} className="mw-lane" data-tone={side} data-active={active === side}>
              <Lane
                projectId={projectId}
                path={
                  side === "source"
                    ? waveformPath.source(projectId, item.id)
                    : side === "master"
                      ? waveformPath.candidate(projectId, candidate!.id)
                      : waveformPath.reference(projectId, item.reference_file!)
                }
                left={(playback.offset ?? 0) / duration}
                width={playback.duration / duration}
              />
            </div>
          ))}
          <div ref={playhead} className="mw-playhead" aria-hidden="true" />
        </div>
      </div>
    </div>
  );
}

function Lane({
  projectId,
  path,
  left,
  width,
}: {
  projectId: string;
  path: string;
  left: number;
  width: number;
}) {
  const peaks = useMasterWaveform(projectId, path);
  return (
    <div className="mw-lane-clip" style={{ left: `${left * 100}%`, width: `${width * 100}%` }}>
      {peaks.data ? (
        <PeaksCanvas peaks={peaks.data} />
      ) : peaks.error ? (
        <span className="mw-lane-note" role="alert">
          {errorMessage(peaks.error)}
        </span>
      ) : (
        <AudioLines size={18} label="Drawing the waveform" />
      )}
    </div>
  );
}
