import { AnimatePresence, motion } from "motion/react";

import { renderFileUrl } from "../../api/audio";
import type { Render } from "../../api/types";
import { formatDate } from "../../format";
import { fadeUp } from "../../design/motion";
import { Progress } from "../ui/Feedback";
import { Icon } from "../ui/Icon";
import {
  MIX_KEY,
  type Side,
  type VersionKey,
  isActiveRender,
  isComparable,
  isWholeSession,
  renderKindLabel,
} from "./versions";

interface VersionHistoryProps {
  projectId: string;
  renders: Render[];
  aKey: VersionKey | null;
  bKey: VersionKey | null;
  /** ISO time of the last change to the session (tracks, master bus). */
  sessionUpdatedAt: string;
  onPick: (side: Side, key: VersionKey) => void;
}

function PickButtons({
  versionKey,
  aKey,
  bKey,
  disabled,
  name,
  onPick,
}: {
  versionKey: VersionKey;
  aKey: VersionKey | null;
  bKey: VersionKey | null;
  disabled: boolean;
  name: string;
  onPick: (side: Side, key: VersionKey) => void;
}) {
  return (
    <span className="ms-pick" role="group" aria-label={`Compare ${name} as`}>
      {(["A", "B"] as const).map((side) => {
        const picked = (side === "A" ? aKey : bKey) === versionKey;
        return (
          <button
            key={side}
            type="button"
            className="ms-pick-btn"
            data-side={side}
            aria-pressed={picked}
            aria-label={`Use ${name} as ${side}`}
            disabled={disabled}
            onClick={() => onPick(side, versionKey)}
          >
            {side}
          </button>
        );
      })}
    </span>
  );
}

function statusText(render: Render): string {
  switch (render.status) {
    case "queued":
      return "Queued";
    case "running":
      return "Rendering";
    case "failed":
      return "Failed";
    default:
      return "Done";
  }
}

/** Every version of the session: the live mix, then renders newest first. */
export function VersionHistory({
  projectId,
  renders,
  aKey,
  bKey,
  sessionUpdatedAt,
  onPick,
}: VersionHistoryProps) {
  const changedAt = new Date(sessionUpdatedAt).getTime();
  return (
    <ol className="ms-history">
      <li
        className="ms-history-row"
        data-picked={aKey === MIX_KEY || bKey === MIX_KEY || undefined}
      >
        <span className="ms-history-icon" aria-hidden="true">
          <Icon name="layers" size={16} />
        </span>
        <span className="ms-history-main">
          <span className="ms-history-name">Original mix</span>
          <span className="ms-history-meta">Live · current settings · not measured</span>
        </span>
        <PickButtons
          versionKey={MIX_KEY}
          aKey={aKey}
          bKey={bKey}
          disabled={false}
          name="the original mix"
          onPick={onPick}
        />
      </li>
      <AnimatePresence initial={false}>
        {renders.map((render) => {
          const comparable = isComparable(render);
          const analysis = render.analysis;
          const lufs = analysis?.loudness.integrated_lufs;
          const stale = new Date(render.created_at).getTime() < changedAt;
          const name = `${renderKindLabel(render)} from ${formatDate(render.created_at)}`;
          return (
            <motion.li
              key={render.id}
              layout="position"
              className="ms-history-row"
              data-status={render.status}
              data-picked={aKey === render.id || bKey === render.id || undefined}
              variants={fadeUp}
              initial="hidden"
              animate="visible"
              exit="exit"
            >
              <span className="ms-history-icon" aria-hidden="true">
                <Icon
                  name={render.kind === "export" ? "download" : "disc"}
                  size={16}
                  active={isActiveRender(render)}
                />
              </span>
              <span className="ms-history-main">
                <span className="ms-history-name">
                  {renderKindLabel(render)}
                  <span className="ms-history-time">{formatDate(render.created_at)}</span>
                </span>
                {isActiveRender(render) ? (
                  <span className="ms-history-progress" role="status">
                    <Progress label={`${statusText(render)} ${name}`} size="sm" />
                    <span className="ms-history-meta">{statusText(render)}...</span>
                  </span>
                ) : render.status === "failed" ? (
                  <span className="ms-history-meta ms-error">
                    <Icon name="error" size={13} /> Failed{render.error ? `: ${render.error}` : ""}
                  </span>
                ) : (
                  <span className="ms-history-meta tech">
                    {analysis
                      ? `${lufs === null || lufs === undefined ? "n/a" : lufs.toFixed(1)} LUFS · ${analysis.levels.true_peak_dbtp.toFixed(1)} dBTP`
                      : "Not measured"}
                    {!isWholeSession(render) && " · excerpt"}
                    {stale && " · before latest changes"}
                  </span>
                )}
              </span>
              {render.status === "done" && render.file_name && (
                <a
                  className="ms-history-download"
                  href={renderFileUrl(projectId, render.id)}
                  download={render.file_name}
                  aria-label={`Download ${name}`}
                  title="Download"
                >
                  <Icon name="download" size={15} />
                </a>
              )}
              <PickButtons
                versionKey={render.id}
                aKey={aKey}
                bKey={bKey}
                disabled={!comparable}
                name={name}
                onPick={onPick}
              />
            </motion.li>
          );
        })}
      </AnimatePresence>
    </ol>
  );
}
