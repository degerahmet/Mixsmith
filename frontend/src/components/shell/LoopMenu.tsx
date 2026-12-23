import { useState } from "react";

import { MIN_LOOP_SECONDS } from "../../audio/engine";
import { formatTime } from "../../audio/format";
import { usePlaybackController, usePlaybackState } from "../../audio/playback";
import { Button, IconButton } from "../ui/Button";
import { Popover } from "../ui/Menu";

/** Pick the part to repeat, from the playhead. Dragging on the timeline ruler does the same. */
export function LoopMenu({ duration, disabled }: { duration: number; disabled: boolean }) {
  const controller = usePlaybackController();
  const { loopRange } = usePlaybackState();
  const [start, setStart] = useState<number | null>(null);
  const from = loopRange?.start ?? start;

  function setFrom() {
    const position = Math.min(controller.engine.position, duration - MIN_LOOP_SECONDS);
    setStart(position);
    // Keep the end when it still comes after the new start.
    const end = loopRange && loopRange.end > position + MIN_LOOP_SECONDS ? loopRange.end : duration;
    controller.setLoopRange({ start: position, end });
  }

  function setTo() {
    const begin = from ?? 0;
    const end = Math.max(begin + MIN_LOOP_SECONDS, controller.engine.position);
    controller.setLoopRange({ start: begin, end });
  }

  return (
    <Popover
      label="Loop a section"
      side="top"
      trigger={
        <IconButton
          icon="chevron-down"
          size="sm"
          label="Loop a section"
          className="gt-loop-menu"
          disabled={disabled}
          noTooltip
        />
      }
    >
      <div className="loop-menu">
        <p className="type-label">Loop a section</p>
        <p className="type-caption tech" role="status">
          {loopRange
            ? `${formatTime(loopRange.start)} to ${formatTime(loopRange.end)}`
            : "The whole session"}
        </p>
        <div className="loop-menu-row">
          <Button size="sm" onClick={setFrom}>
            Start at playhead
          </Button>
          <Button size="sm" onClick={setTo}>
            End at playhead
          </Button>
        </div>
        <Button
          size="sm"
          variant="ghost"
          disabled={!loopRange}
          onClick={() => {
            setStart(null);
            controller.setLoopRange(null);
          }}
        >
          Clear section
        </Button>
        <p className="type-caption muted">You can also drag across the timeline ruler.</p>
      </div>
    </Popover>
  );
}
