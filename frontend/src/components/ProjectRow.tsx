import { useState } from "react";
import { Link } from "react-router";

import { errorMessage } from "../api/client";
import type { Project } from "../api/types";
import { formatDate, formatFormat } from "../format";
import { useDeleteProject, useUpdateProject } from "../hooks/useProjects";
import { ProjectForm } from "./ProjectForm";

export function ProjectRow({ project }: { project: Project }) {
  const [mode, setMode] = useState<"view" | "rename" | "confirm-delete">("view");
  const update = useUpdateProject();
  const remove = useDeleteProject();

  if (mode === "rename") {
    return (
      <li className="item">
        <ProjectForm
          initial={{ name: project.name, description: project.description ?? "" }}
          submitLabel="Save"
          isSubmitting={update.isPending}
          serverError={update.error ? errorMessage(update.error) : undefined}
          onSubmit={async (input) => {
            try {
              await update.mutateAsync({ id: project.id, input });
              setMode("view");
            } catch {
              // The error is shown from update.error.
            }
          }}
          onCancel={() => {
            update.reset();
            setMode("view");
          }}
        />
      </li>
    );
  }

  return (
    <li className="item">
      <div className="item-body">
        <h3 className="item-title">
          <Link to={`/studio/${project.id}`}>{project.name}</Link>
        </h3>
        {project.description && <p className="item-description">{project.description}</p>}
        <p className="item-meta">
          {formatFormat(project.settings)} · {project.session_count}{" "}
          {project.session_count === 1 ? "session" : "sessions"} · Updated{" "}
          <time dateTime={project.updated_at}>{formatDate(project.updated_at)}</time>
        </p>
        {mode === "confirm-delete" && (
          <p className="item-meta" role="alert">
            The project is removed and its workspace folder moves to the trash folder in your data
            directory.
          </p>
        )}
        {remove.error && (
          <p className="form-error" role="alert">
            {errorMessage(remove.error)}
          </p>
        )}
      </div>
      <div className="row item-actions">
        {mode === "confirm-delete" ? (
          <>
            <button
              type="button"
              className="btn btn-danger"
              disabled={remove.isPending}
              onClick={() => remove.mutate(project.id)}
            >
              {remove.isPending ? "Deleting..." : "Confirm delete"}
            </button>
            <button type="button" className="btn" onClick={() => setMode("view")}>
              Cancel
            </button>
          </>
        ) : (
          <>
            <Link to={`/studio/${project.id}`} className="btn btn-primary">
              Open
            </Link>
            <button
              type="button"
              className="btn"
              onClick={() => setMode("rename")}
              aria-label={`Rename ${project.name}`}
            >
              Rename
            </button>
            <button
              type="button"
              className="btn btn-ghost-danger"
              onClick={() => setMode("confirm-delete")}
              aria-label={`Delete ${project.name}`}
            >
              Delete
            </button>
          </>
        )}
      </div>
    </li>
  );
}
