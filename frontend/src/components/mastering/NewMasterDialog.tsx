import { useState } from "react";

import { errorMessage } from "../../api/client";
import type { MasteringCreateInput } from "../../api/masteringTypes";
import type { AudioSession, ProjectSettings, Render, Track } from "../../api/types";
import { useCreateMastering } from "../../hooks/useMastering";
import { InputField, SelectField } from "../FormField";
import { Button } from "../ui/Button";
import { Dialog } from "../ui/Dialog";
import { isComparable, renderLabel } from "./versions";

/** Choose what to master: the session's mix, a finished render, or an imported file. */
export function NewMasterDialog({
  projectId,
  session,
  tracks,
  renders,
  settings,
  open,
  onClose,
  onCreated,
}: {
  projectId: string;
  session: AudioSession;
  tracks: Track[];
  renders: Render[];
  settings: ProjectSettings;
  open: boolean;
  onClose: () => void;
  onCreated: (id: string) => void;
}) {
  const create = useCreateMastering(projectId);
  const [source, setSource] = useState("session");
  const [name, setName] = useState("");

  function submit() {
    const [kind, id] = source.split(":");
    const input: MasteringCreateInput =
      kind === "render"
        ? { render_id: id }
        : kind === "track"
          ? { track_id: Number(id) }
          : { session_id: session.id };
    if (name.trim()) input.name = name.trim();
    // The project's own delivery targets, set in its settings.
    input.targets = {
      integrated_lufs: settings.target_lufs,
      true_peak_dbtp: settings.true_peak_ceiling_db,
      loudness_tolerance_lu: 0.5,
      max_limiter_reduction_db: 4,
      max_crest_loss_db: 4,
    };
    create.mutate(input, { onSuccess: (item) => onCreated(item.id) });
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => !next && onClose()}
      title="New master"
      description="Mixsmith measures the source and prepares a first chain. The source is never changed."
      size="sm"
    >
      <form
        className="stack"
        onSubmit={(event) => {
          event.preventDefault();
          submit();
        }}
      >
        <SelectField
          label="Source"
          value={source}
          hint={
            source === "session"
              ? "Every track with its effects and the master bus, as the mix is now."
              : undefined
          }
          options={[
            { value: "session", label: `The mix: ${session.name}` },
            ...renders
              .filter(isComparable)
              .map((r) => ({ value: `render:${r.id}`, label: `Render: ${renderLabel(r)}` })),
            ...tracks
              .filter((t) => t.channels <= 2)
              .map((t) => ({ value: `track:${t.id}`, label: `Imported file: ${t.name}` })),
          ]}
          onChange={(event) => setSource(event.target.value)}
        />
        <InputField
          label="Name (optional)"
          value={name}
          maxLength={120}
          onChange={(event) => setName(event.target.value)}
        />
        {create.error && (
          <p className="ms-error small" role="alert">
            {errorMessage(create.error)}
          </p>
        )}
        <Button type="submit" variant="primary" icon="sparkles" loading={create.isPending}>
          Create master
        </Button>
      </form>
    </Dialog>
  );
}
