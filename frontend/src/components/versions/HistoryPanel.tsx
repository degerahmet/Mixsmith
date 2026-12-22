import { useQuery } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";

import { errorMessage } from "../../api/client";
import { getImportReport } from "../../api/imports";
import type { Revision } from "../../api/types";
import {
  useEngineSnapshot,
  usePlaybackController,
  usePlaybackState,
  versionKey,
} from "../../audio/playback";
import { formatDate } from "../../format";
import { useRevisionActions, useRevisions } from "../../hooks/useVersions";
import { FeedbackControls } from "../assistant/FeedbackControls";
import { ImportReportView } from "../projects/ImportReportView";
import { ErrorMessage, Loading } from "../Status";
import { Button, IconButton } from "../ui/Button";
import { Dialog } from "../ui/Dialog";
import { Icon } from "../ui/Icon";
import { Menu, MenuItem, MenuSeparator } from "../ui/Menu";
import { useToast } from "../ui/useToast";
import { formatBytes, revisionName, revisionPlayback, startsBranch } from "./revision";
import { RevisionCompare } from "./RevisionCompare";

const PAGE = 50;

interface Pick {
  a: string | null;
  b: string | null;
}

function RenameForm({
  revision,
  onSave,
  onCancel,
}: {
  revision: Revision;
  onSave: (label: string | null) => void;
  onCancel: () => void;
}) {
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const label = new FormData(event.currentTarget).get("label");
    onSave(typeof label === "string" && label.trim() ? label.trim() : null);
  }
  return (
    <form className="vh-rename" onSubmit={submit}>
      <input
        name="label"
        className="ai-feedback-input"
        aria-label={`Name of version ${revision.number}`}
        defaultValue={revision.label ?? ""}
        placeholder={`Version ${revision.number}`}
        maxLength={200}
        autoFocus
        onKeyDown={(event) => event.key === "Escape" && onCancel()}
      />
      <Button type="submit" size="sm">
        Save
      </Button>
    </form>
  );
}

/** What was carried over, for a session that came from a DAW project. */
function SessionImportReport({ projectId, sessionId }: { projectId: string; sessionId: number }) {
  const report = useQuery({
    queryKey: ["import-report", projectId, sessionId],
    queryFn: ({ signal }) => getImportReport(projectId, sessionId, signal),
    staleTime: Infinity,
  });
  if (!report.data || report.data.findings.length === 0) return null;
  return <ImportReportView findings={report.data.findings} />;
}

function RevisionRow({
  projectId,
  sessionId,
  revision,
  pick,
  onPick,
  onRestore,
  onPreview,
  onUpdate,
}: {
  projectId: string;
  sessionId: number;
  revision: Revision;
  pick: Pick;
  onPick: (side: "a" | "b") => void;
  onRestore: () => void;
  onPreview: () => void;
  onUpdate: (input: { label?: string | null; decision?: Revision["decision"] }) => void;
}) {
  const controller = usePlaybackController();
  const { version } = usePlaybackState();
  const { playing } = useEngineSnapshot();
  const [open, setOpen] = useState(false);
  const [renaming, setRenaming] = useState(false);
  const name = revisionName(revision);
  const playback = revisionPlayback(revision);
  const audible = playback !== null && versionKey(version) === versionKey(playback);
  const rendering = revision.preview.state === "rendering";
  const lufs = revision.metrics?.integrated_lufs;
  const peak = revision.metrics?.true_peak_dbtp;

  function listen() {
    if (!playback) {
      onPreview();
      return;
    }
    if (audible && playing) {
      controller.engine.pause();
      return;
    }
    controller.setVersion(playback);
    void controller.engine.play();
  }

  return (
    <li
      className="vh-row"
      data-current={revision.is_current || undefined}
      data-branch={!revision.on_current_branch || undefined}
      data-decision={revision.decision ?? undefined}
    >
      <span className="vh-node" aria-hidden="true">
        <Icon name={revision.author === "agent" ? "sparkles" : "music"} size={13} />
      </span>
      <div className="vh-main">
        {renaming ? (
          <RenameForm
            revision={revision}
            onCancel={() => setRenaming(false)}
            onSave={(label) => {
              setRenaming(false);
              onUpdate({ label });
            }}
          />
        ) : (
          <div className="vh-title">
            <button
              type="button"
              className="vh-name"
              aria-expanded={open}
              onClick={() => setOpen(!open)}
            >
              {name}
            </button>
            {revision.is_current && <span className="tag">Current</span>}
            {revision.decision && (
              <span className="tag tag-neutral">
                {revision.decision === "accepted" ? "Accepted" : "Rejected"}
              </span>
            )}
          </div>
        )}
        <p className="vh-summary">{revision.summary}</p>
        <p className="vh-meta">
          {revision.author === "agent" ? "Assistant" : "You"} · {formatDate(revision.created_at)}
          {startsBranch(revision) && ` · continues version ${revision.parent_number}`}
        </p>
        {typeof lufs === "number" && (
          <p className="vh-meta tech">
            {lufs.toFixed(1)} LUFS{typeof peak === "number" && ` · ${peak.toFixed(1)} dBTP`}
          </p>
        )}
        {revision.preview.state === "failed" && (
          <p className="ai-error" role="alert">
            <Icon name="error" size={13} /> {revision.preview.error ?? "The preview failed."}
          </p>
        )}
        {open && (
          <div className="vh-details">
            {revision.explanation && <p>{revision.explanation}</p>}
            {revision.changes.length > 0 ? (
              <ul className="vh-changes">
                {revision.changes.map((change) => (
                  <li key={change}>{change}</li>
                ))}
              </ul>
            ) : (
              <p className="type-caption muted">No recorded changes.</p>
            )}
            {revision.kind === "import" && (
              <SessionImportReport projectId={projectId} sessionId={sessionId} />
            )}
            <FeedbackControls projectId={projectId} target="revision" targetId={revision.id} />
          </div>
        )}
      </div>
      <div className="vh-actions">
        <IconButton
          icon={rendering ? "disc" : playback ? (audible && playing ? "pause" : "play") : "refresh"}
          size="sm"
          active={rendering}
          disabled={rendering}
          label={
            rendering
              ? `Rendering ${name}`
              : !playback
                ? revision.preview.state === "missing"
                  ? `Render ${name} again to listen`
                  : `Render ${name} to listen`
                : audible && playing
                  ? "Pause"
                  : `Listen to ${name}`
          }
          onClick={listen}
        />
        {(["a", "b"] as const).map((side) => (
          <button
            key={side}
            type="button"
            className="ms-pick-btn"
            data-side={side.toUpperCase()}
            aria-pressed={pick[side] === revision.id}
            aria-label={`Compare ${name} as ${side.toUpperCase()}`}
            onClick={() => onPick(side)}
          >
            {side.toUpperCase()}
          </button>
        ))}
        <Menu
          trigger={<IconButton icon="more" size="sm" label={`Actions for ${name}`} noTooltip />}
        >
          <MenuItem icon="undo" disabled={revision.is_current} onSelect={onRestore}>
            Restore this version
          </MenuItem>
          <MenuItem icon="pencil" onSelect={() => setRenaming(true)}>
            Rename
          </MenuItem>
          <MenuSeparator />
          <MenuItem
            icon="check"
            onSelect={() =>
              onUpdate({ decision: revision.decision === "accepted" ? null : "accepted" })
            }
          >
            {revision.decision === "accepted" ? "Clear accepted mark" : "Accept"}
          </MenuItem>
          <MenuItem
            icon="x"
            onSelect={() =>
              onUpdate({ decision: revision.decision === "rejected" ? null : "rejected" })
            }
          >
            {revision.decision === "rejected" ? "Clear rejected mark" : "Reject"}
          </MenuItem>
        </Menu>
      </div>
    </li>
  );
}

/** Every saved version of the session: listen, compare, name, and restore. */
export function HistoryPanel({ projectId, sessionId }: { projectId: string; sessionId: number }) {
  const [limit, setLimit] = useState(PAGE);
  const [pick, setPick] = useState<Pick>({ a: null, b: null });
  const [incomplete, setIncomplete] = useState<Revision | null>(null);
  const revisions = useRevisions(projectId, sessionId, limit);
  const { update, restore, preview, cleanup } = useRevisionActions(projectId, sessionId);
  const toast = useToast();
  const page = revisions.data;

  function runRestore(revision: Revision, skipMissing = false) {
    if (!page) return;
    restore.mutate(
      {
        id: revision.id,
        input: {
          expected_revision: page.session_revision,
          request_id: crypto.randomUUID?.() ?? `${revision.id}-${page.session_revision}`,
          skip_missing: skipMissing,
        },
      },
      {
        onSuccess: ({ missing_tracks }) => {
          setIncomplete(null);
          toast({
            title: `${revisionName(revision)} restored`,
            description:
              missing_tracks.length > 0
                ? `Left out because the audio is gone: ${missing_tracks.join(", ")}.`
                : "Saved as a new version. Nothing after it was lost.",
            tone: "success",
          });
        },
        onError: (error) => {
          if (/can no longer be found/.test(errorMessage(error)) && !skipMissing)
            setIncomplete(revision);
        },
      },
    );
  }

  function choose(side: "a" | "b", id: string) {
    setPick((current) => {
      const other = side === "a" ? "b" : "a";
      return {
        ...current,
        [side]: current[side] === id ? null : id,
        ...(current[other] === id ? { [other]: null } : {}),
      };
    });
  }

  if (revisions.isPending) return <Loading label="Loading history" />;
  if (revisions.isError || !page) {
    return <ErrorMessage message={errorMessage(revisions.error)} onRetry={revisions.refetch} />;
  }

  const error = update.error ?? (incomplete ? null : restore.error) ?? preview.error;
  const unused = cleanup.data;
  return (
    <div className="vh">
      {error && (
        <p className="ai-error" role="alert">
          <Icon name="error" size={14} /> {errorMessage(error)}
        </p>
      )}
      {pick.a && pick.b && (
        <RevisionCompare
          key={`${pick.a}:${pick.b}`}
          projectId={projectId}
          sessionId={sessionId}
          a={pick.a}
          b={pick.b}
          onRender={(id) => preview.mutate(id)}
          onClose={() => setPick({ a: null, b: null })}
        />
      )}
      {page.items.length === 0 ? (
        <p className="muted">
          No versions yet. Every change you or the assistant makes is saved here.
        </p>
      ) : (
        <>
          {(!pick.a || !pick.b) && (
            <p className="type-caption muted">Pick A on one version and B on another to compare.</p>
          )}
          <ol className="vh-list" aria-label="Versions, newest first">
            {page.items.map((revision) => (
              <RevisionRow
                key={revision.id}
                projectId={projectId}
                sessionId={sessionId}
                revision={revision}
                pick={pick}
                onPick={(side) => choose(side, revision.id)}
                onRestore={() => runRestore(revision)}
                onPreview={() => preview.mutate(revision.id)}
                onUpdate={(input) => update.mutate({ id: revision.id, input })}
              />
            ))}
          </ol>
          <div className="vh-footer">
            {page.total > page.items.length && (
              <Button size="sm" onClick={() => setLimit(Math.min(200, limit + PAGE))}>
                Show older versions
              </Button>
            )}
            <Button
              size="sm"
              variant="ghost"
              icon="trash"
              loading={cleanup.isPending}
              onClick={() => cleanup.mutate(true)}
            >
              Clean up previews
            </Button>
          </div>
        </>
      )}
      <Dialog
        open={unused?.dry_run === true}
        onOpenChange={(open) => !open && cleanup.reset()}
        title="Clean up previews"
        size="sm"
        footer={
          <>
            <Button onClick={() => cleanup.reset()}>Close</Button>
            {unused && unused.files > 0 && (
              <Button variant="danger" onClick={() => cleanup.mutate(false)}>
                Delete {unused.files} {unused.files === 1 ? "file" : "files"}
              </Button>
            )}
          </>
        }
      >
        {unused && unused.files > 0 ? (
          <p>
            {unused.files} preview {unused.files === 1 ? "file is" : "files are"} not in use (
            {formatBytes(unused.bytes)}). Your originals, exports, and every version stay. A preview
            can be rendered again at any time.
          </p>
        ) : (
          <p>Every preview is in use. There is nothing to delete.</p>
        )}
      </Dialog>
      <Dialog
        open={incomplete !== null}
        onOpenChange={(open) => !open && setIncomplete(null)}
        title="Some audio is missing"
        size="sm"
        footer={
          <>
            <Button onClick={() => setIncomplete(null)}>Cancel</Button>
            <Button
              variant="primary"
              loading={restore.isPending}
              onClick={() => incomplete && runRestore(incomplete, true)}
            >
              Restore without them
            </Button>
          </>
        }
      >
        <p>{restore.error ? errorMessage(restore.error) : ""}</p>
      </Dialog>
    </div>
  );
}
