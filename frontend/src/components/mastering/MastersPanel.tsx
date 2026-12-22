import type { MasteringCandidate, MasteringEdit } from "../../api/masteringTypes";
import type { MasteringJob } from "../../hooks/useMastering";
import { isActiveJob } from "../../hooks/useMastering";
import { CHECK_ICONS, CHECK_LABELS } from "./compare";
import { EmptyState } from "../Status";
import { Button, IconButton } from "../ui/Button";
import { Progress } from "../ui/Feedback";
import { Icon } from "../ui/Icon";

const time = new Intl.DateTimeFormat(undefined, { timeStyle: "short" });

function measuredLine(candidate: MasteringCandidate): string {
  const base = candidate.analysis?.base;
  if (!base) return "Not measured";
  const lufs = base.loudness.integrated_lufs;
  return `${lufs === null ? "n/a" : lufs.toFixed(1)} LUFS, ${base.levels.true_peak_dbtp.toFixed(1)} dBTP`;
}

/** Rendered versions of this master, newest first. */
export function MastersPanel({
  candidates,
  shownId,
  stale,
  working,
  onShow,
  onJob,
  onEdit,
}: {
  candidates: MasteringCandidate[];
  shownId: string | null;
  stale: boolean;
  working: boolean;
  onShow: (id: string) => void;
  onJob: (job: MasteringJob) => void;
  onEdit: (edit: MasteringEdit) => void;
}) {
  const newestFirst = [...candidates].sort((a, b) => b.created_at.localeCompare(a.created_at));
  return (
    <div className="mw-masters">
      <Button
        size="sm"
        icon="layers"
        disabled={working}
        title="Renders dynamic, balanced, and loud versions of this source, one after another"
        onClick={() => onJob({ kind: "alternatives" })}
      >
        Make three alternatives
      </Button>
      {newestFirst.length === 0 ? (
        <EmptyState title="No masters yet" icon="disc">
          <p className="muted small">Render a master to hear and measure these settings.</p>
        </EmptyState>
      ) : (
        <ul className="mw-list">
          {newestFirst.map((candidate) => {
            const active = isActiveJob(candidate.status);
            const done = candidate.status === "done";
            const region = candidate.duration_seconds !== null;
            return (
              <li
                key={candidate.id}
                className="mw-master"
                data-shown={candidate.id === shownId || undefined}
              >
                <button
                  type="button"
                  className="mw-master-main"
                  disabled={!done}
                  aria-pressed={candidate.id === shownId}
                  onClick={() => onShow(candidate.id)}
                >
                  <span className="mw-master-name">
                    {candidate.name}
                    <span className="mw-master-time">
                      {time.format(new Date(candidate.created_at))}
                    </span>
                  </span>
                  <span className="mw-tags">
                    {candidate.finalized_at && <span className="tag">Final</span>}
                    {region && <span className="tag tag-neutral">Preview</span>}
                    {done && candidate.outdated && (
                      <span
                        className="tag tag-neutral"
                        title="The settings changed after this master was rendered"
                      >
                        Older settings
                      </span>
                    )}
                  </span>
                  {done && <span className="tech mw-master-meta">{measuredLine(candidate)}</span>}
                  {candidate.evaluation && (
                    <span className="mw-check" data-status={candidate.evaluation.status}>
                      <Icon name={CHECK_ICONS[candidate.evaluation.status]} size={14} />
                      {CHECK_LABELS[candidate.evaluation.status]}
                    </span>
                  )}
                  {candidate.status === "cancelled" && (
                    <span className="mw-master-meta">Cancelled</span>
                  )}
                </button>
                {active && (
                  <div className="mw-progress">
                    <Progress label={`Rendering ${candidate.name}`} size="sm" />
                    <span className="mw-master-meta">
                      {candidate.stage ?? (candidate.status === "queued" ? "Waiting" : "Working")}
                    </span>
                  </div>
                )}
                {candidate.error && (
                  <p className="ms-error small" role="alert">
                    {candidate.error}
                  </p>
                )}
                <div className="mw-row">
                  {active && (
                    <Button
                      size="sm"
                      variant="ghost"
                      icon="x"
                      onClick={() => onJob({ kind: "cancel", candidateId: candidate.id })}
                    >
                      Cancel
                    </Button>
                  )}
                  {done && !region && !candidate.finalized_at && (
                    <Button
                      size="sm"
                      variant="ghost"
                      icon="star"
                      title={stale ? "The mix changed since; this keeps the older mix" : undefined}
                      onClick={() =>
                        onJob({
                          kind: "finalize",
                          candidateId: candidate.id,
                          acceptStale: stale,
                        })
                      }
                    >
                      Mark as final
                    </Button>
                  )}
                  {done && candidate.outdated && (
                    <Button
                      size="sm"
                      variant="ghost"
                      icon="reset"
                      onClick={() => onEdit({ kind: "config", config: candidate.config })}
                    >
                      Use these settings
                    </Button>
                  )}
                  {!active && (
                    <IconButton
                      icon="trash"
                      size="sm"
                      variant="ghost-danger"
                      label={`Delete ${candidate.name}`}
                      onClick={() => onJob({ kind: "delete", candidateId: candidate.id })}
                    />
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
