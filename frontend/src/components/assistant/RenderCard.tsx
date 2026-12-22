import type { Render } from "../../api/types";
import { formatDb, formatTime } from "../../audio/format";
import {
  isPlayableRender,
  useEngineSnapshot,
  usePlaybackController,
  usePlaybackState,
} from "../../audio/playback";
import { Button, IconButton } from "../ui/Button";
import { Icon } from "../ui/Icon";
import { useAssistantContext } from "./context";
import { FeedbackControls } from "./FeedbackControls";
import { renderLabel } from "./format";

function renderDuration(render: Render): number {
  return render.analysis?.duration_seconds ?? render.duration_seconds ?? 0;
}

/**
 * A render a tool call produced or used, checked against the session's real renders.
 * A/B switches the shared playback engine between this file and the live mix, keeping
 * the playhead. Nothing here is simulated: an unfinished render cannot be played.
 */
export function RenderCard({ render }: { render: Render }) {
  const { projectId } = useAssistantContext();
  const controller = usePlaybackController();
  const state = usePlaybackState();
  const { playing } = useEngineSnapshot();
  const label = renderLabel(render);
  const lufs = render.analysis?.loudness.integrated_lufs ?? null;
  const loaded =
    state.session?.projectId === projectId &&
    state.session.sessionId === render.session_id &&
    isPlayableRender(render);
  const onRender = state.version.kind === "render" && state.version.renderId === render.id;
  const excerpt = render.start_seconds > 0;

  function choose(version: "a" | "b") {
    if (version === "a") controller.setVersion({ kind: "mix" });
    else {
      controller.setVersion({
        kind: "render",
        renderId: render.id,
        label,
        duration: renderDuration(render),
        offset: render.start_seconds,
      });
    }
  }

  return (
    <div className="ai-render" data-status={render.status}>
      <div className="ai-render-head">
        <span className="ai-render-icon">
          <Icon
            name={render.kind === "export" ? "download" : "disc"}
            size={17}
            active={onRender && playing}
          />
        </span>
        <div className="ai-render-meta">
          <p className="type-label">{label}</p>
          <p className="type-caption tech">
            {render.status !== "done"
              ? render.status === "failed"
                ? "Render failed"
                : "Rendering..."
              : [
                  formatTime(renderDuration(render), false),
                  lufs !== null ? formatDb(lufs, "LUFS") : null,
                  render.format.toUpperCase(),
                ]
                  .filter(Boolean)
                  .join(" · ")}
          </p>
        </div>
        {loaded && (
          <IconButton
            icon={playing && onRender ? "pause" : "play"}
            label={playing && onRender ? "Pause" : `Play ${label}`}
            variant="secondary"
            size="sm"
            onClick={() => {
              if (!onRender) choose("b");
              controller.toggle();
            }}
          />
        )}
      </div>
      {loaded ? (
        <>
          <div className="ai-ab" role="group" aria-label="Compare with the live mix">
            <Button
              size="sm"
              variant={onRender ? "ghost" : "soft"}
              aria-pressed={!onRender}
              onClick={() => choose("a")}
            >
              A · Live mix
            </Button>
            <Button
              size="sm"
              variant={onRender ? "soft" : "ghost"}
              aria-pressed={onRender}
              onClick={() => choose("b")}
            >
              B · This render
            </Button>
          </div>
          {excerpt && (
            <p className="type-caption muted">
              Excerpt from {formatTime(render.start_seconds, false)}, in sync with the live mix.
            </p>
          )}
        </>
      ) : (
        render.status === "done" && (
          <p className="type-caption muted">Open this session in the studio to listen.</p>
        )
      )}
      {render.status === "done" && (
        <FeedbackControls projectId={projectId} target="render" targetId={render.id} />
      )}
    </div>
  );
}
