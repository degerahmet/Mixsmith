/**
 * Vocal separation: the dialog that explains and starts it (or says how to install it), and
 * the notices that follow a running job.
 */
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";

import { errorMessage } from "../../api/client";
import type { Separation, SeparationSupport, Track } from "../../api/types";
import {
  isSeparating,
  useCancelSeparation,
  useCreateSeparation,
  useSeparations,
  useSeparationSupport,
} from "../../hooks/useSeparation";
import { CopyButton } from "../CopyButton";
import { ErrorMessage, Loading } from "../Status";
import { Button } from "../ui/Button";
import { Dialog } from "../ui/Dialog";
import { Progress } from "../ui/Feedback";
import { Icon } from "../ui/Icon";
import { useToast } from "../ui/useToast";

function NotInstalled({ support }: { support: SeparationSupport }) {
  const megabytes = Math.round(support.download_bytes / 1e6);
  if (support.downloading) {
    return (
      <p>
        {support.problem} ({megabytes} MB). This happens once. You can keep working, and this window
        changes by itself when it is ready.
      </p>
    );
  }
  return (
    <>
      <p>
        {support.problem}. It is optional: the model alone is a {megabytes} MB download, and the
        library it runs on needs more. Run this in the Mixsmith folder. It shows the sizes and asks
        before it downloads anything.
      </p>
      <div className="separation-command">
        <code>{support.setup_command}</code>
        <CopyButton text={support.setup_command} label="Copy the command" caption="Copy" />
      </div>
    </>
  );
}

function Explanation({ track, support }: { track: Track; support: SeparationSupport }) {
  const tooLong = track.duration_seconds > support.max_seconds;
  return (
    <>
      <ul className="separation-facts">
        <li>
          You get two new tracks: vocals and instrumental. Together they add up to the source.
        </li>
        <li>{track.name} is muted, not changed. Undo everything from History.</li>
        <li>It runs on this computer and can take several minutes. You can keep working.</li>
        {track.effects.length > 0 && (
          <li>The new tracks start without the effects of {track.name}.</li>
        )}
      </ul>
      {tooLong && (
        <p className="text-danger" role="alert">
          Only files up to {Math.round(support.max_seconds / 60)} minutes can be separated.
        </p>
      )}
      <p className="muted">
        Model: {support.model} ({support.model_license}). Traces of other instruments can remain, so
        listen to the result.
      </p>
    </>
  );
}

export function SeparationDialog({
  projectId,
  sessionId,
  track,
  onClose,
}: {
  projectId: string;
  sessionId: number;
  /** The track to separate. The dialog is open while it is set. */
  track: Track | undefined;
  onClose: () => void;
}) {
  const open = track !== undefined;
  const support = useSeparationSupport(open);
  const create = useCreateSeparation(projectId);
  // Newest first.
  const latest = useSeparations(projectId, sessionId).data?.find(
    (job) => job.track_id === track?.id,
  );
  const running = latest !== undefined && isSeparating(latest);

  function close() {
    create.reset();
    onClose();
  }

  const ready =
    track && support.data?.available && track.duration_seconds <= support.data.max_seconds;

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => !next && close()}
      title="Separate vocals"
      description={track?.name}
      size="sm"
      footer={
        <>
          <Button variant="ghost" onClick={close}>
            {support.data?.available === false ? "Close" : "Cancel"}
          </Button>
          {support.data?.available && (
            <Button
              variant="primary"
              icon="mic"
              disabled={!ready || running}
              loading={create.isPending}
              onClick={() => track && create.mutate(track.id, { onSuccess: close })}
            >
              {running ? "Already running" : "Separate"}
            </Button>
          )}
        </>
      }
    >
      <div className="stack-sm">
        {support.isPending && <Loading label="Checking vocal separation" />}
        {support.isError && (
          <ErrorMessage message={errorMessage(support.error)} onRetry={support.refetch} />
        )}
        {support.data && !support.data.available && <NotInstalled support={support.data} />}
        {support.data?.available && track && <Explanation track={track} support={support.data} />}
        {latest?.status === "failed" && !create.error && (
          <p className="text-danger">Last time: {latest.error}</p>
        )}
        {create.error && (
          <p className="text-danger" role="alert">
            {errorMessage(create.error)}
          </p>
        )}
      </div>
    </Dialog>
  );
}

function stage(job: Separation): string {
  if (job.status === "queued") return "Waiting to separate the vocals of";
  return job.progress === null ? "Loading the model for" : "Separating the vocals of";
}

/** Progress of running separations, and a toast for each one that ends while here. */
export function SeparationNotices({
  projectId,
  sessionId,
  onDone,
}: {
  projectId: string;
  sessionId: number;
  /** Called with the new vocal track. */
  onDone: (trackId: number) => void;
}) {
  const queryClient = useQueryClient();
  const toast = useToast();
  const jobs = useSeparations(projectId, sessionId).data;
  const cancel = useCancelSeparation(projectId);
  // Jobs seen running, so old results do not show up again on every visit.
  const followed = useRef(new Set<string>());

  useEffect(() => {
    for (const job of jobs ?? []) {
      if (isSeparating(job)) {
        followed.current.add(job.id);
        continue;
      }
      if (!followed.current.delete(job.id)) continue;
      if (job.status === "failed") {
        toast({
          title: `${job.track_name}: vocals not separated`,
          description: job.error ?? undefined,
          tone: "error",
        });
      }
      if (job.status !== "done") continue;
      void queryClient.invalidateQueries({ queryKey: ["projects"] });
      if (job.vocals_track_id !== null) onDone(job.vocals_track_id);
      toast({
        title: "Vocals separated",
        description: `${job.track_name} is muted, and its two parts are new tracks.`,
        tone: "success",
      });
    }
  }, [jobs, onDone, queryClient, toast]);

  return (
    <>
      {jobs?.filter(isSeparating).map((job) => (
        <div key={job.id} className="notice separation-notice">
          <Icon name="mic" size={16} active />
          <span>
            {stage(job)} {job.track_name}
          </span>
          <Progress
            size="sm"
            label={`Separating ${job.track_name}`}
            value={job.progress ?? undefined}
            showValue
          />
          <button
            type="button"
            className="notice-close"
            disabled={cancel.isPending}
            onClick={() => cancel.mutate(job.id)}
          >
            Stop
          </button>
        </div>
      ))}
    </>
  );
}
