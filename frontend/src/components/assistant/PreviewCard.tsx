import type { AssistantRun, RunPreview } from "../../api/types";
import { formatTime } from "../../audio/format";
import { useEngineSnapshot, usePlaybackController, usePlaybackState } from "../../audio/playback";
import { useDecideRun } from "../../hooks/useAssistant";
import { errorMessage } from "../../api/client";
import { useLoudnessMatch } from "../mastering/useLoudnessMatch";
import { Button } from "../ui/Button";
import { Icon } from "../ui/Icon";
import { useAssistantContext } from "./context";
import { TrackChip } from "./TrackChip";

const METRICS = [
  { key: "integrated_lufs", label: "Loudness", unit: "LUFS" },
  { key: "true_peak_dbtp", label: "True peak", unit: "dBTP" },
  { key: "sample_peak_dbfs", label: "Sample peak", unit: "dBFS" },
  { key: "crest_factor_db", label: "Crest factor", unit: "dB" },
  { key: "correlation", label: "Stereo correlation", unit: "" },
] as const;

function shown(value: unknown, unit: string): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return "not measured";
  return `${value.toFixed(unit ? 1 : 2)}${unit ? ` ${unit}` : ""}`;
}

type Side = "mix" | "before" | "after";

/**
 * Before, after, or the live mix, on the shared playback engine. The renders sit at
 * `start_seconds` on the timeline, so switching keeps the musical moment. While one of them
 * plays, the louder one is turned down to match the other.
 */
function CompareButtons({ preview, sessionId }: { preview: RunPreview; sessionId: number | null }) {
  const { projectId } = useAssistantContext();
  const controller = usePlaybackController();
  const { session, version } = usePlaybackState();
  const { playing } = useEngineSnapshot();
  const loaded = session?.projectId === projectId && session.sessionId === sessionId;
  const renderIds = { before: preview.before_render_id, after: preview.after_render_id };
  const current: Side | null =
    version.kind === "mix"
      ? "mix"
      : version.renderId === renderIds.before
        ? "before"
        : version.renderId === renderIds.after
          ? "after"
          : null;

  const { integrated_lufs: before } = preview.before;
  const { integrated_lufs: after } = preview.after;
  const difference = typeof before === "number" && typeof after === "number" ? after - before : 0;
  const louder = difference > 0 ? renderIds.after : renderIds.before;
  const comparing = current === "before" || current === "after";
  useLoudnessMatch(controller, comparing ? louder : null, Math.abs(difference));

  function choose(side: Side) {
    if (side === current) {
      controller.toggle();
      return;
    }
    const { engine } = controller;
    if (side === "mix") {
      controller.setVersion({ kind: "mix" });
    } else {
      const renderId = renderIds[side];
      if (!renderId) return;
      controller.setVersion({
        kind: "render",
        renderId,
        label: side === "before" ? "Before" : "After",
        duration: preview.duration_seconds,
        offset: preview.start_seconds,
      });
      const end = preview.start_seconds + preview.duration_seconds;
      const { position } = engine;
      if (position < preview.start_seconds || position >= end) engine.seek(preview.start_seconds);
    }
    if (!engine.getSnapshot().playing) controller.toggle();
  }

  const button = (side: Side, label: string) => (
    <Button
      size="sm"
      variant={side === current ? "soft" : "ghost"}
      icon={side === current && playing ? "pause" : "play"}
      aria-pressed={side === current}
      disabled={!loaded}
      onClick={() => choose(side)}
    >
      {label}
    </Button>
  );
  return (
    <div className="ai-ab" role="group" aria-label="Listen before and after">
      {renderIds.before && button("before", "Before")}
      {renderIds.after && button("after", "After")}
      {button("mix", "Live mix")}
    </div>
  );
}

/**
 * What a run changed, for the user to judge: both versions to listen to, measurements of
 * each, and keep or undo. Measurements are facts, never a verdict on how it sounds.
 */
export function PreviewCard({ run }: { run: AssistantRun }) {
  const { projectId, tracks } = useAssistantContext();
  const decide = useDecideRun(projectId);
  const { preview, decision } = run;
  const answer = (choice: "accept" | "reject") =>
    decide.mutate({ conversationId: run.conversation_id, runId: run.id, decision: choice });
  const rows = METRICS.filter(
    ({ key }) =>
      typeof preview?.before[key] === "number" || typeof preview?.after[key] === "number",
  );
  const affected = (preview?.affected_tracks ?? []).map((ref) => ({
    ...ref,
    track: tracks.find((track) => track.id === ref.id),
  }));
  const failed = preview?.checks.filter((check) => !check.passed) ?? [];

  return (
    <section className="ai-render ai-preview" aria-label="Changes to review">
      <div className="ai-render-head">
        <span className="ai-render-icon">
          <Icon name="layers" size={17} />
        </span>
        <div className="ai-render-meta">
          <p className="type-label">
            {decision === "accepted"
              ? "Changes kept"
              : decision === "rejected"
                ? "Changes undone"
                : "Changes to review"}
          </p>
          <p className="type-caption tech">
            {preview
              ? `Revision ${preview.after_revision} · was ${preview.before_revision}`
              : `Revision ${run.output_revision ?? "?"}`}
          </p>
        </div>
      </div>
      {affected.length > 0 && (
        <ul className="ai-msg-refs" aria-label="Affected tracks">
          {affected.map(({ id, name, track }) => (
            <li key={id}>
              {track ? <TrackChip track={track} /> : <span className="ai-ref-chip">{name}</span>}
            </li>
          ))}
        </ul>
      )}
      <ul className="ai-preview-changes" aria-label="What changed">
        {run.changes.map((change, index) => (
          <li key={index}>{change.text}</li>
        ))}
      </ul>
      {preview?.after_render_id && (
        <>
          <CompareButtons preview={preview} sessionId={run.session_id} />
          <p className="type-caption muted">
            {Math.round(preview.duration_seconds)} s
            {preview.start_seconds > 0 ? ` from ${formatTime(preview.start_seconds, false)}` : ""},
            same part of the song in both.{" "}
            {typeof preview.before.integrated_lufs === "number" &&
            typeof preview.after.integrated_lufs === "number"
              ? "Matched in loudness while you compare, so the louder one does not seem better."
              : "Not matched in loudness, so the louder one can seem better."}
          </p>
        </>
      )}
      {rows.length > 0 && (
        <table className="ai-preview-table">
          <thead>
            <tr>
              <th scope="col">Measured</th>
              <th scope="col">Before</th>
              <th scope="col">After</th>
            </tr>
          </thead>
          <tbody>
            {rows.map(({ key, label, unit }) => (
              <tr key={key}>
                <th scope="row">{label}</th>
                <td className="tech">{shown(preview?.before[key], unit)}</td>
                <td className="tech">{shown(preview?.after[key], unit)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {failed.map((check) => (
        <p key={check.name} className="ai-notice">
          <Icon name="alert" size={13} />
          {check.message}
        </p>
      ))}
      {preview?.problem && (
        <p className="ai-notice">
          <Icon name="alert" size={13} />
          No preview: {preview.problem}
        </p>
      )}
      {decide.error && (
        <p className="ai-error" role="alert">
          {errorMessage(decide.error)}
        </p>
      )}
      {!run.active && decision !== "rejected" && (
        <div className="ai-preview-actions">
          {decision === null && (
            <Button
              size="sm"
              variant="primary"
              icon="check"
              disabled={decide.isPending}
              onClick={() => answer("accept")}
            >
              Keep
            </Button>
          )}
          <Button
            size="sm"
            variant="secondary"
            icon="undo"
            disabled={decide.isPending || !run.can_undo}
            onClick={() => answer("reject")}
          >
            Undo changes
          </Button>
          {!run.can_undo && (
            <span className="type-caption muted">
              The session was edited too, so this can no longer be undone in one step.
            </span>
          )}
        </div>
      )}
    </section>
  );
}
