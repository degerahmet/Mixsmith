import { motion } from "motion/react";
import type { ReactNode } from "react";
import { Link, useLocation } from "react-router";

import { usePlaybackState } from "../../audio/playback";
import { spring } from "../../design/motion";
import { useFavorites } from "../projects/favorites";
import { ProjectArtwork } from "../projects/ProjectArtwork";
import { forgetRecent, markOpened, useRecentProjects } from "../projects/recent";
import { useProjectDetails } from "../projects/useProjectDetails";
import { IconButton } from "../ui/Button";
import { Icon, type IconName } from "../ui/Icon";
import { ThemeToggle } from "../ui/ThemeToggle";
import { Tooltip } from "../ui/Tooltip";
import { ProviderStatus } from "./ProviderStatus";
import { SIDEBAR_SHORTCUT, SIDEBAR_WIDTH, type SidebarMode } from "./sidebarMode";
import { useOpenAssistant } from "./useOpenAssistant";

export function BrandMark({ size = 32 }: { size?: number }) {
  return (
    <span className="brand-mark" style={{ width: size, height: size }} aria-hidden="true">
      <Icon name="audio-lines" size={Math.round(size * 0.56)} animation="pulse" />
    </span>
  );
}

function Indicator() {
  return (
    <motion.span
      layoutId="nav-indicator"
      className="nav-indicator"
      transition={spring.layout}
      aria-hidden="true"
    />
  );
}

interface ItemProps {
  icon: IconName;
  label: string;
  compact: boolean;
  active?: boolean;
  to?: string;
  onClick?: () => void;
  extra?: ReactNode;
}

/** One navigation entry: a link or a button, with the gliding active pill. */
function SideItem({ icon, label, compact, active = false, to, onClick, extra }: ItemProps) {
  const content = (
    <>
      {active && <Indicator />}
      <Icon name={icon} size={18} />
      {!compact && <span className="nav-text">{label}</span>}
      {!compact && extra}
    </>
  );
  const common = {
    className: active ? "nav-link active" : "nav-link",
    "aria-label": compact ? label : undefined,
    "aria-current": active ? ("page" as const) : undefined,
  };
  const element = to ? (
    <Link to={to} onClick={onClick} {...common}>
      {content}
    </Link>
  ) : (
    <button type="button" onClick={onClick} {...common}>
      {content}
    </button>
  );
  return compact ? (
    <Tooltip content={label} side="right">
      {element}
    </Tooltip>
  ) : (
    element
  );
}

function RecentSection({ compact }: { compact: boolean }) {
  const ids = useRecentProjects().slice(0, compact ? 3 : 5);
  const { projects } = useProjectDetails(ids, forgetRecent);
  const { pathname } = useLocation();
  const playingId = usePlaybackState().session?.projectId;
  if (projects.length === 0) return null;
  return (
    <section className="sidebar-section" aria-label="Recent projects">
      {!compact && (
        <h2 className="sidebar-label">
          <Icon name="clock" size={12} /> Recent
        </h2>
      )}
      <ul className="sidebar-projects">
        {projects.map((project) => {
          const href = `/studio/${project.id}`;
          const active = pathname.startsWith(href);
          const link = (
            <Link
              to={href}
              className={active ? "sidebar-project active" : "sidebar-project"}
              aria-current={active ? "page" : undefined}
              aria-label={compact ? `Open ${project.name}` : undefined}
              onClick={() => markOpened(project.id)}
            >
              <ProjectArtwork id={project.id} size="thumb" />
              {!compact && <span className="sidebar-project-name">{project.name}</span>}
              {!compact && playingId === project.id && (
                <Icon name="volume" size={14} label="Loaded in the player" className="muted" />
              )}
            </Link>
          );
          return (
            <li key={project.id}>
              {compact ? (
                <Tooltip content={project.name} side="right">
                  {link}
                </Tooltip>
              ) : (
                link
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function FavoritesSection({ compact, active }: { compact: boolean; active: boolean }) {
  const ids = useFavorites();
  const { projects } = useProjectDetails(compact ? [] : ids.slice(0, 5));
  if (compact || ids.length === 0) {
    return (
      <SideItem
        icon="star"
        label="Favorites"
        compact={compact}
        active={active}
        to="/projects?filter=favorites#library"
      />
    );
  }
  return (
    <section className="sidebar-section" aria-label="Favorite projects">
      <h2 className="sidebar-label">
        <Link to="/projects?filter=favorites#library" className="sidebar-label-link">
          <Icon name="star" size={12} /> Favorites
          <span className="tech">{ids.length}</span>
        </Link>
      </h2>
      <ul className="sidebar-projects">
        {projects.map((project) => (
          <li key={project.id}>
            <Link
              to={`/studio/${project.id}`}
              className="sidebar-project"
              onClick={() => markOpened(project.id)}
            >
              <ProjectArtwork id={project.id} size="thumb" />
              <span className="sidebar-project-name">{project.name}</span>
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}

/**
 * The shared sidebar: brand, navigation, recent and favorite projects, assistant status.
 * Three modes (expanded, compact, hidden) with a smooth width change.
 */
export function Sidebar({ mode, onToggle }: { mode: SidebarMode; onToggle: () => void }) {
  const { pathname, search, hash } = useLocation();
  const { open: openAssistant } = useOpenAssistant();
  const compact = mode !== "expanded";
  const hidden = mode === "hidden";
  const onProjects = pathname === "/projects";
  const favoritesActive = onProjects && new URLSearchParams(search).get("filter") === "favorites";
  const libraryActive = onProjects && hash === "#library" && !favoritesActive;

  return (
    <motion.aside
      className="sidebar"
      data-mode={mode}
      data-collapsed={compact}
      animate={{ width: SIDEBAR_WIDTH[mode] }}
      initial={false}
      transition={spring.soft}
      aria-label="Sidebar"
      inert={hidden}
      aria-hidden={hidden || undefined}
    >
      <div className="sidebar-inner">
        <div className="sidebar-top">
          <Link to="/projects" className="brand" aria-label="Mixsmith, home">
            <BrandMark />
            {!compact && <span className="brand-name">Mixsmith</span>}
          </Link>
          <Tooltip
            content={mode === "expanded" ? "Compact sidebar" : "Hide sidebar"}
            side="right"
            shortcut={SIDEBAR_SHORTCUT}
          >
            <IconButton
              icon="panel-left"
              size="sm"
              noTooltip
              label={mode === "expanded" ? "Make sidebar compact" : "Hide sidebar"}
              aria-keyshortcuts="Control+B Meta+B"
              onClick={onToggle}
            />
          </Tooltip>
        </div>

        <nav className="sidebar-nav" aria-label="Main">
          <SideItem
            icon="home"
            label="Home"
            compact={compact}
            to="/projects"
            active={onProjects && !libraryActive && !favoritesActive}
          />
          <SideItem
            icon="disc"
            label="Projects"
            compact={compact}
            to="/projects#library"
            active={libraryActive}
          />
          <SideItem
            icon="sparkles"
            label="Assistant"
            compact={compact}
            onClick={() => openAssistant()}
          />
          <FavoritesSection compact={compact} active={favoritesActive} />
        </nav>

        <div className="sidebar-scroll" data-lenis-prevent>
          <RecentSection compact={compact} />
        </div>

        <div className="sidebar-footer">
          <ProviderStatus compact={compact} />
          <nav className="sidebar-nav" aria-label="App">
            <SideItem
              icon="settings"
              label="Settings"
              compact={compact}
              to="/settings"
              active={pathname === "/settings"}
            />
            {import.meta.env.DEV && (
              <SideItem
                icon="palette"
                label="Design system"
                compact={compact}
                to="/design"
                active={pathname === "/design"}
              />
            )}
          </nav>
          <div className="sidebar-row">
            <ThemeToggle />
            {!compact && <span className="sidebar-local">Local first · on this machine</span>}
          </div>
        </div>
      </div>
    </motion.aside>
  );
}
