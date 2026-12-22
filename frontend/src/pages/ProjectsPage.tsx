import { useEffect } from "react";
import { useNavigate, useSearchParams } from "react-router";

import { errorMessage } from "../api/client";
import { PROJECTS_PAGE_SIZE } from "../api/projects";
import { Pagination } from "../components/Pagination";
import { ProjectForm } from "../components/ProjectForm";
import { ProjectRow } from "../components/ProjectRow";
import { EmptyState, ErrorMessage, Loading } from "../components/Status";
import { useCreateProject, useProjects } from "../hooks/useProjects";

export function ProjectsPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const navigate = useNavigate();
  const page = Math.max(1, Number(searchParams.get("page")) || 1);
  const projects = useProjects(page);
  const create = useCreateProject();

  const total = projects.data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / PROJECTS_PAGE_SIZE));

  function setPage(next: number) {
    setSearchParams(next === 1 ? {} : { page: String(next) });
  }

  // After deleting the last project on a page, step back to a page that has projects.
  useEffect(() => {
    if (projects.data && page > totalPages) {
      setSearchParams(totalPages === 1 ? {} : { page: String(totalPages) }, { replace: true });
    }
  }, [projects.data, page, totalPages, setSearchParams]);

  return (
    <div className="stack-lg">
      <title>Projects | Mixsmith</title>
      <section className="card" aria-labelledby="new-project-heading">
        <h1 id="new-project-heading">New project</h1>
        <ProjectForm
          submitLabel="Create project"
          isSubmitting={create.isPending}
          serverError={create.error ? errorMessage(create.error) : undefined}
          onSubmit={async (input) => {
            try {
              const project = await create.mutateAsync(input);
              navigate(`/studio/${project.id}`);
            } catch {
              // The error is shown from create.error.
            }
          }}
        />
      </section>

      <section className="card" aria-labelledby="projects-heading" aria-busy={projects.isFetching}>
        <div className="row row-between">
          <h2 id="projects-heading">Projects</h2>
          {projects.data && <span className="muted">{total} total</span>}
        </div>
        {projects.isPending ? (
          <Loading label="Loading projects" />
        ) : projects.isError ? (
          <ErrorMessage message={errorMessage(projects.error)} onRetry={projects.refetch} />
        ) : projects.data.items.length === 0 ? (
          <EmptyState title="No projects yet">
            <p className="muted">Create one above. Each project gets its own folder on disk.</p>
          </EmptyState>
        ) : (
          <>
            <ul className="item-list">
              {projects.data.items.map((project) => (
                <ProjectRow key={project.id} project={project} />
              ))}
            </ul>
            <Pagination page={page} totalPages={totalPages} onPageChange={setPage} />
          </>
        )}
      </section>
    </div>
  );
}
