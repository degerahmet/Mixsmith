import { useState } from "react";
import { Link, useParams } from "react-router";

import { ApiError, errorMessage } from "../api/client";
import type { ProjectDetail } from "../api/types";
import { CopyButton } from "../components/CopyButton";
import { InputField } from "../components/FormField";
import { ProjectForm } from "../components/ProjectForm";
import { ProjectSettingsForm } from "../components/ProjectSettingsForm";
import { EmptyState, ErrorMessage, Loading } from "../components/Status";
import { formatDate, formatFormat } from "../format";
import { type Errors, useForm } from "../hooks/useForm";
import { useCreateSession, useProject, useUpdateProject } from "../hooks/useProjects";

export function StudioPage() {
  const { projectId = "" } = useParams();
  const project = useProject(projectId);

  if (project.isPending) return <Loading label="Opening project" />;
  if (project.isError) {
    if (project.error instanceof ApiError && project.error.status === 404) {
      return (
        <section className="card narrow-card">
          <title>Project not found | Mixsmith</title>
          <h1>Project not found</h1>
          <p className="muted">It may have been deleted.</p>
          <Link to="/projects" className="btn btn-primary">
            Back to projects
          </Link>
        </section>
      );
    }
    return <ErrorMessage message={errorMessage(project.error)} onRetry={project.refetch} />;
  }
  // Remount the panels when switching projects so forms start from that project's values.
  return <Studio key={project.data.id} project={project.data} />;
}

function Studio({ project }: { project: ProjectDetail }) {
  const originals = project.folders.find((folder) => folder.name === "originals");

  return (
    <div className="stack-lg">
      <title>{`${project.name} | Mixsmith`}</title>
      <ProjectHeader project={project} />

      <section className="card" aria-labelledby="tracks-heading">
        <h2 id="tracks-heading">Tracks</h2>
        <EmptyState title="No audio imported yet">
          <p className="muted">
            Importing stems from the studio comes next. For now you can place audio files in the
            originals folder:
          </p>
          {originals && <code className="path">{originals.path}</code>}
        </EmptyState>
      </section>

      <SessionsPanel project={project} />

      <section className="card" aria-labelledby="settings-heading">
        <h2 id="settings-heading">Project settings</h2>
        <ProjectSettingsForm projectId={project.id} settings={project.settings} />
      </section>

      <section className="card" aria-labelledby="workspace-heading">
        <div className="stack-sm">
          <h2 id="workspace-heading">Workspace</h2>
          <p className="muted">Everything for this project stays in these folders on your disk.</p>
        </div>
        <ul className="folder-list">
          {project.folders.map((folder) => (
            <li key={folder.name} className="folder">
              <div className="item-body">
                <span className="item-title">{folder.name}/</span>
                <span className="item-meta">{folder.description}</span>
                <code className="path">{folder.path}</code>
              </div>
              <CopyButton text={folder.path} label={`Copy path of ${folder.name}`} />
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}

function ProjectHeader({ project }: { project: ProjectDetail }) {
  const [renaming, setRenaming] = useState(false);
  const update = useUpdateProject();

  return (
    <section className="card" aria-labelledby="project-heading">
      {renaming ? (
        <ProjectForm
          initial={{ name: project.name, description: project.description ?? "" }}
          submitLabel="Save"
          isSubmitting={update.isPending}
          serverError={update.error ? errorMessage(update.error) : undefined}
          onSubmit={async (input) => {
            try {
              await update.mutateAsync({ id: project.id, input });
              setRenaming(false);
            } catch {
              // The error is shown from update.error.
            }
          }}
          onCancel={() => {
            update.reset();
            setRenaming(false);
          }}
        />
      ) : (
        <div className="row row-between row-top">
          <div className="stack-sm">
            <p className="eyebrow">Studio</p>
            <h1 id="project-heading">{project.name}</h1>
            {project.description && <p className="item-description">{project.description}</p>}
            <p className="item-meta">
              {formatFormat(project.settings)} · Target {project.settings.target_lufs} LUFS ·
              Updated <time dateTime={project.updated_at}>{formatDate(project.updated_at)}</time>
            </p>
          </div>
          <button type="button" className="btn" onClick={() => setRenaming(true)}>
            Rename
          </button>
        </div>
      )}
    </section>
  );
}

type SessionValues = { name: string };

function validateSession(values: SessionValues): Errors<SessionValues> {
  if (!values.name.trim()) return { name: "Name is required." };
  if (values.name.length > 200) return { name: "Keep it under 200 characters." };
  return {};
}

function SessionsPanel({ project }: { project: ProjectDetail }) {
  const create = useCreateSession(project.id);
  const form = useForm({ name: "" }, validateSession);

  const submit = form.handleSubmit(async ({ name }) => {
    try {
      await create.mutateAsync({ name: name.trim() });
      form.reset();
    } catch {
      // The error is shown from create.error.
    }
  });

  return (
    <section className="card" aria-labelledby="sessions-heading">
      <div className="stack-sm">
        <h2 id="sessions-heading">Sessions</h2>
        <p className="muted">Separate mixes of the same song, such as a radio edit.</p>
      </div>
      <ul className="item-list">
        {project.sessions.map((session) => (
          <li key={session.id} className="item">
            <div className="item-body">
              <span className="item-title">{session.name}</span>
              <span className="item-meta">
                {formatFormat({ sample_rate: session.sample_rate, bit_depth: session.bit_depth })}
                {session.tempo_bpm !== null && ` · ${session.tempo_bpm} BPM`}
              </span>
            </div>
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
