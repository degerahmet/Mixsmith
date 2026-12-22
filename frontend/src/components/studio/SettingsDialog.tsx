import { useEffect, useRef, useState } from "react";

import { errorMessage } from "../../api/client";
import type { ProjectDetail } from "../../api/types";
import { formatFormat } from "../../format";
import { type Errors, useForm } from "../../hooks/useForm";
import { useCreateSession, useUpdateProject } from "../../hooks/useProjects";
import { CopyButton } from "../CopyButton";
import { InputField } from "../FormField";
import { ProjectForm } from "../ProjectForm";
import { ProjectSettingsForm } from "../ProjectSettingsForm";

type SessionValues = { name: string };

function validateSession(values: SessionValues): Errors<SessionValues> {
  if (!values.name.trim()) return { name: "Name is required." };
  if (values.name.length > 200) return { name: "Keep it under 200 characters." };
  return {};
}

function Sessions({ project }: { project: ProjectDetail }) {
  const create = useCreateSession(project.id);
  const form = useForm({ name: "" }, validateSession);
  const submit = form.handleSubmit(async ({ name }) => {
    try {
      await create.mutateAsync({ name: name.trim() });
      form.reset();
    } catch {
      // Shown from create.error.
    }
  });
  return (
    <section className="stack" aria-labelledby="sessions-heading">
      <div className="stack-sm">
        <h3 id="sessions-heading">Sessions</h3>
        <p className="muted small">Separate mixes of the same song, such as a radio edit.</p>
      </div>
      <ul className="item-list">
        {project.sessions.map((session) => (
          <li key={session.id} className="item item-compact">
            <span className="item-title">{session.name}</span>
            <span className="item-meta">
              {formatFormat({ sample_rate: session.sample_rate, bit_depth: session.bit_depth })}
            </span>
          </li>
        ))}
      </ul>
      <form className="row row-bottom" onSubmit={submit} noValidate>
        <div className="grow">
          <InputField label="New session" placeholder="Radio edit" {...form.field("name")} />
        </div>
        <button type="submit" className="btn" disabled={create.isPending}>
          {create.isPending ? "Adding..." : "Add session"}
        </button>
      </form>
      {create.error && (
        <p className="form-error" role="alert">
          {errorMessage(create.error)}
        </p>
      )}
    </section>
  );
}

function Rename({ project }: { project: ProjectDetail }) {
  const update = useUpdateProject();
  const [saved, setSaved] = useState(false);
  return (
    <section className="stack" aria-labelledby="rename-heading">
      <h3 id="rename-heading">Project</h3>
      <ProjectForm
        initial={{ name: project.name, description: project.description ?? "" }}
        submitLabel="Save"
        isSubmitting={update.isPending}
        serverError={update.error ? errorMessage(update.error) : undefined}
        onSubmit={async (input) => {
          setSaved(false);
          try {
            await update.mutateAsync({ id: project.id, input });
            setSaved(true);
          } catch {
            // Shown from update.error.
          }
        }}
      />
      {saved && (
        <span className="muted small" role="status">
          Saved
        </span>
      )}
    </section>
  );
}

export function SettingsDialog({
  project,
  open,
  onClose,
}: {
  project: ProjectDetail;
  open: boolean;
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement | null>(null);

  useEffect(() => {
    const element = dialog.current;
    if (!element) return;
    if (open && !element.open) element.showModal();
    if (!open && element.open) element.close();
  }, [open]);

  return (
    <dialog
      ref={dialog}
      className="dialog"
      aria-labelledby="settings-dialog-heading"
      onClose={onClose}
    >
      <header className="dialog-header">
        <h2 id="settings-dialog-heading">Project settings</h2>
        <button type="button" className="btn btn-small" onClick={onClose}>
          Close
        </button>
      </header>
      {open && (
        <div className="dialog-body">
          <Rename project={project} />
          <section className="stack" aria-labelledby="mix-settings-heading">
            <h3 id="mix-settings-heading">Mix and export</h3>
            <ProjectSettingsForm projectId={project.id} settings={project.settings} />
          </section>
          <Sessions project={project} />
          <section className="stack" aria-labelledby="workspace-heading">
            <div className="stack-sm">
              <h3 id="workspace-heading">Workspace</h3>
              <p className="muted small">Everything for this project stays in these folders.</p>
            </div>
            <ul className="folder-list">
              {project.folders.map((folder) => (
                <li key={folder.name} className="folder">
                  <div className="item-body">
                    <span className="item-title">{folder.name}/</span>
                    <code className="path">{folder.path}</code>
                  </div>
                  <CopyButton text={folder.path} label={`Copy path of ${folder.name}`} />
                </li>
              ))}
            </ul>
          </section>
        </div>
      )}
    </dialog>
  );
}
