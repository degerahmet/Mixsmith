import { LayoutGroup } from "motion/react";
import { type CSSProperties, useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";

import { errorMessage } from "../api/client";
import { PROJECTS_PAGE_SIZE } from "../api/projects";
import type { Project, ProjectDetail } from "../api/types";
import { Pagination } from "../components/Pagination";
import { ProjectForm } from "../components/ProjectForm";
import { useFavorites } from "../components/projects/favorites";
import { ImportDialog } from "../components/projects/ImportDialog";
import { ProjectArtwork } from "../components/projects/ProjectArtwork";
import { ProjectCard, ProjectListRow } from "../components/projects/ProjectCard";
import { forgetRecent, markOpened, useRecentProjects } from "../components/projects/recent";
import { useProjectDetails } from "../components/projects/useProjectDetails";
import { requestWorkspaceMode } from "../components/shell/workspaceMode";
import { EmptyState, ErrorMessage } from "../components/Status";
import { Button } from "../components/ui/Button";
import { Dialog } from "../components/ui/Dialog";
import { AudioLines, Skeleton } from "../components/ui/Feedback";
import { Icon, type IconName } from "../components/ui/Icon";
import { Reveal, Stagger, StaggerItem } from "../components/ui/Reveal";
import { SearchField } from "../components/ui/SearchField";
import { SegmentedControl } from "../components/ui/Tabs";
import type { TrackColor } from "../design/trackColors";
import { useCreateProject, useProjects } from "../hooks/useProjects";

type View = "grid" | "list";
type Sort = "recent" | "name" | "created";
type Filter = "all" | "favorites";

const VIEW_KEY = "mixsmith.projects.view";
const SORT_KEY = "mixsmith.projects.sort";

function readChoice<T extends string>(key: string, allowed: readonly T[], fallback: T): T {
  const value = localStorage.getItem(key);
  return (allowed as readonly string[]).includes(value ?? "") ? (value as T) : fallback;
}

function sortProjects(projects: Project[], sort: Sort): Project[] {
  if (sort === "recent") return projects; // The server already orders by last change.
  const copy = [...projects];
  if (sort === "name") copy.sort((a, b) => a.name.localeCompare(b.name));
  else copy.sort((a, b) => b.created_at.localeCompare(a.created_at));
  return copy;
}

function greeting(hour: number): string {
  if (hour < 5) return "Late session";
  if (hour < 12) return "Good morning";
  if (hour < 18) return "Good afternoon";
  return "Good evening";
}

/** Recently opened projects, read from the API so every detail is real. */
function RecentlyOpened({ projects }: { projects: ProjectDetail[] }) {
  if (projects.length === 0) return null;
  return (
    <Reveal as="section" className="recent">
      <h2 className="section-heading" id="recent-heading">
        Jump back in
      </h2>
      <ul className="recent-list" aria-labelledby="recent-heading" data-lenis-prevent>
        {projects.map((project) => (
          <li key={project.id}>
            <Link
              to={`/studio/${project.id}`}
              className="recent-item"
              onClick={() => markOpened(project.id)}
            >
              <ProjectArtwork id={project.id} size="thumb" />
              <span className="recent-name">{project.name}</span>
            </Link>
          </li>
        ))}
      </ul>
    </Reveal>
  );
}

interface CreativeAction {
  key: string;
  title: string;
  text: string;
  icon: IconName;
  color: TrackColor;
  onClick: () => void;
}

function CreativeCards({ actions }: { actions: CreativeAction[] }) {
  return (
    <section aria-labelledby="create-heading" className="stack">
      <h2 className="section-heading" id="create-heading">
        What are we making?
      </h2>
      <Stagger as="div" className="creative-grid">
        {actions.map((action) => (
          <StaggerItem key={action.key}>
            <button
              type="button"
              className="creative-card"
              style={
                {
                  "--track": `var(--track-${action.color})`,
                  "--track-soft": `var(--track-${action.color}-soft)`,
                } as CSSProperties
              }
              onClick={action.onClick}
            >
              <span className="creative-icon">
                <Icon name={action.icon} size={22} />
              </span>
              <span className="creative-title">{action.title}</span>
              <span className="creative-text">{action.text}</span>
            </button>
          </StaggerItem>
        ))}
      </Stagger>
    </section>
  );
}

function SkeletonGrid() {
  return (
    <div className="project-grid" aria-hidden="true">
      {Array.from({ length: 6 }, (_, index) => (
        <div key={index} className="project-card project-card-skeleton">
          <div className="project-skeleton-art">
            <Skeleton height="100%" radius="var(--radius-lg)" />
            {index === 0 && <AudioLines size={26} />}
          </div>
          <Skeleton width="70%" height="1.1rem" />
          <Skeleton width="45%" height="0.8rem" />
        </div>
      ))}
    </div>
  );
}

export function ProjectsPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const navigate = useNavigate();
  const page = Math.max(1, Number(searchParams.get("page")) || 1);
  const filter: Filter = searchParams.get("filter") === "favorites" ? "favorites" : "all";
  const projects = useProjects(page);
  const create = useCreateProject();
  const favorites = useFavorites();
  const recentIds = useRecentProjects().slice(0, 6);
  const recent = useProjectDetails(recentIds, forgetRecent);
  const last = recent.projects[0] ?? null;

  const [newOpen, setNewOpen] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [view, setView] = useState<View>(() => readChoice(VIEW_KEY, ["grid", "list"], "grid"));
  const [sort, setSort] = useState<Sort>(() =>
    readChoice(SORT_KEY, ["recent", "name", "created"], "recent"),
  );
  const hello = useMemo(() => greeting(new Date().getHours()), []);

  useEffect(() => localStorage.setItem(VIEW_KEY, view), [view]);
  useEffect(() => localStorage.setItem(SORT_KEY, sort), [sort]);

  const total = projects.data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / PROJECTS_PAGE_SIZE));

  function updateParams(changes: Record<string, string | null>, replace = false) {
    const next = new URLSearchParams(searchParams);
    for (const [key, value] of Object.entries(changes)) {
      if (value === null) next.delete(key);
      else next.set(key, value);
    }
    setSearchParams(next, { replace, preventScrollReset: true });
  }

  function setPage(next: number) {
    updateParams({ page: next === 1 ? null : String(next) });
  }

  // After deleting the last project on a page, step back to a page that has projects.
  useEffect(() => {
    if (projects.data && page > totalPages) {
      const next = new URLSearchParams(searchParams);
      if (totalPages === 1) next.delete("page");
      else next.set("page", String(totalPages));
      setSearchParams(next, { replace: true });
    }
  }, [projects.data, page, totalPages, searchParams, setSearchParams]);

  const visible = useMemo(() => {
    const items = projects.data?.items ?? [];
    const needle = query.trim().toLowerCase();
    const filtered = items.filter(
      (project) =>
        (filter === "all" || favorites.includes(project.id)) &&
        (!needle ||
          project.name.toLowerCase().includes(needle) ||
          (project.description ?? "").toLowerCase().includes(needle)),
    );
    return sortProjects(filtered, sort);
  }, [projects.data, query, filter, favorites, sort]);

  const filtering = query.trim() !== "" || filter === "favorites";
  const hasProjects = (projects.data?.total ?? 0) > 0;

  function openStudio(id: string, path = "") {
    markOpened(id);
    navigate(`/studio/${id}${path}`);
  }

  function talkToEngineer() {
    if (!last) {
      setNewOpen(true);
      return;
    }
    requestWorkspaceMode("agent");
    openStudio(last.id);
  }

  const creative: CreativeAction[] = [
    {
      key: "mix",
      title: "Mix your tracks",
      text: last
        ? `Balance, pan, and shape “${last.name}”.`
        : "Start a project and bring in your stems.",
      icon: "sliders",
      color: "mint",
      onClick: () => (last ? openStudio(last.id) : setNewOpen(true)),
    },
    {
      key: "master",
      title: "Master your music",
      text: last
        ? `Loudness and polish for “${last.name}”.`
        : "Open a project first, then master its mix.",
      icon: "gauge",
      color: "lavender",
      onClick: () => (last ? openStudio(last.id, "/master") : setNewOpen(true)),
    },
    {
      key: "import",
      title: "Import an existing session",
      text: "Bring a finished mix, stems, or a DAW project into a new project.",
      icon: "upload",
      color: "peach",
      onClick: () => setImportOpen(true),
    },
    {
      key: "ask",
      title: "Ask your AI engineer",
      text: last
        ? "Talk through the mix. It reads measurements, never your raw audio."
        : "Create a project, then ask for mix and master moves.",
      icon: "sparkles",
      color: "sky",
      onClick: talkToEngineer,
    },
  ];

  return (
    <div className="dashboard">
      <title>Home | Mixsmith</title>

      <header className="welcome">
        <div>
          <h1 className="welcome-title">{hello}.</h1>
          <p className="welcome-sub">
            {last
              ? `Pick up “${last.name}” or start something new.`
              : "Every song gets its own workspace on this machine."}
          </p>
        </div>
        <div className="quick-actions">
          <Button variant="primary" icon="plus" onClick={() => setNewOpen(true)}>
            New project
          </Button>
          <Button icon="upload" onClick={() => setImportOpen(true)}>
            Import project
          </Button>
          {last && (
            <Button icon="play" onClick={() => openStudio(last.id)}>
              Continue <small>{last.name}</small>
            </Button>
          )}
          <Button variant="soft" icon="sparkles" onClick={talkToEngineer} disabled={!last}>
            Talk to your engineer
          </Button>
        </div>
      </header>

      <RecentlyOpened projects={recent.projects} />

      {(hasProjects || projects.isPending) && <CreativeCards actions={creative} />}

      <section
        className="library"
        id="library"
        aria-labelledby="library-heading"
        aria-busy={projects.isFetching}
      >
        <div className="library-toolbar">
          <h2 className="section-heading" id="library-heading">
            Your library {projects.data && <span className="library-count tech">{total}</span>}
          </h2>
          <div className="library-controls">
            <SearchField
              value={query}
              onValueChange={setQuery}
              label="Search projects on this page"
              placeholder="Search this page"
            />
            <SegmentedControl
              label="Show"
              value={filter}
              onValueChange={(value) =>
                updateParams({ filter: value === "favorites" ? "favorites" : null }, true)
              }
              items={[
                { value: "all", label: "All" },
                { value: "favorites", label: "Favorites", icon: "star" },
              ]}
            />
            <label className="sort-select">
              <span className="visually-hidden">Sort projects</span>
              <select value={sort} onChange={(event) => setSort(event.target.value as Sort)}>
                <option value="recent">Recently changed</option>
                <option value="name">Name</option>
                <option value="created">Newest first</option>
              </select>
            </label>
            <SegmentedControl
              label="View"
              iconOnly
              value={view}
              onValueChange={setView}
              items={[
                { value: "grid", label: "Grid view", icon: "grid" },
                { value: "list", label: "List view", icon: "list" },
              ]}
            />
          </div>
        </div>
        {totalPages > 1 && filtering && (
          <p className="muted small library-note">
            Search and favorites filter the {projects.data?.items.length ?? 0} projects on this
            page.
          </p>
        )}

        {projects.isPending ? (
          <>
            <SkeletonGrid />
            <span className="visually-hidden" role="status">
              Loading projects...
            </span>
          </>
        ) : projects.isError ? (
          <ErrorMessage message={errorMessage(projects.error)} onRetry={projects.refetch} />
        ) : projects.data.items.length === 0 ? (
          <div className="library-empty">
            <EmptyState title="No projects yet" icon="music">
              <p className="muted">Create one, or import a mix, stems, or a DAW project.</p>
              <div className="row">
                <Button icon="upload" onClick={() => setImportOpen(true)}>
                  Import audio
                </Button>
                <Button variant="primary" icon="plus" onClick={() => setNewOpen(true)}>
                  New project
                </Button>
              </div>
            </EmptyState>
          </div>
        ) : visible.length === 0 ? (
          <EmptyState
            title={filter === "favorites" && !query ? "No favorites here yet" : "No matches"}
            icon={filter === "favorites" ? "star" : "search"}
          >
            <p className="muted">
              {filter === "favorites" && !query
                ? "Star a project to keep it close."
                : "Try another name or clear the search."}
            </p>
          </EmptyState>
        ) : (
          <>
            <LayoutGroup id="library">
              <Stagger
                key={`${view}-${page}-${sort}-${filter}`}
                as="div"
                className={view === "grid" ? "project-grid" : "project-list"}
              >
                {visible.map((project) => (
                  <StaggerItem key={project.id}>
                    {view === "grid" ? (
                      <ProjectCard project={project} favorite={favorites.includes(project.id)} />
                    ) : (
                      <ProjectListRow project={project} favorite={favorites.includes(project.id)} />
                    )}
                  </StaggerItem>
                ))}
              </Stagger>
            </LayoutGroup>
            <Pagination page={page} totalPages={totalPages} onPageChange={setPage} />
          </>
        )}
      </section>

      <Dialog
        open={newOpen}
        onOpenChange={(open) => {
          setNewOpen(open);
          if (!open) create.reset();
        }}
        title="New project"
        description="It gets its own folder on disk, with a “Main mix” session ready for audio."
        size="sm"
      >
        <ProjectForm
          submitLabel="Create project"
          isSubmitting={create.isPending}
          serverError={create.error ? errorMessage(create.error) : undefined}
          onSubmit={async (input) => {
            try {
              const project = await create.mutateAsync(input);
              markOpened(project.id);
              navigate(`/studio/${project.id}`);
            } catch {
              // The error is shown from create.error.
            }
          }}
          onCancel={() => setNewOpen(false)}
        />
      </Dialog>

      <ImportDialog open={importOpen} onOpenChange={setImportOpen} />
    </div>
  );
}
