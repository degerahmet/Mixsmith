import { motion } from "motion/react";
import { useEffect, useRef } from "react";
import { Link, NavLink, Outlet, useLocation } from "react-router";

import { page } from "../design/motion";
import { usePreferences } from "../design/preferencesContext";
import { useSmoothScroll } from "../design/smoothScroll";
import { markOpened } from "./projects/recent";
import { GlobalTransport } from "./shell/GlobalTransport";
import { BrandMark, Sidebar } from "./shell/Sidebar";
import {
  cycleSidebarMode,
  setSidebarMode,
  SIDEBAR_SHORTCUT,
  useSidebarMode,
} from "./shell/sidebarMode";
import { useOpenAssistant } from "./shell/useOpenAssistant";
import { IconButton } from "./ui/Button";
import { Icon } from "./ui/Icon";
import { ThemeToggle } from "./ui/ThemeToggle";
import { Tooltip } from "./ui/Tooltip";

/** Small screens: the sidebar becomes a bottom tab bar that sits under the player. */
function MobileNav() {
  const { open } = useOpenAssistant();
  return (
    <nav className="mobile-nav" aria-label="Main">
      <NavLink to="/projects" end className="mobile-nav-link">
        <Icon name="home" size={20} />
        <span>Home</span>
      </NavLink>
      <Link to="/projects#library" className="mobile-nav-link">
        <Icon name="disc" size={20} />
        <span>Projects</span>
      </Link>
      <button type="button" className="mobile-nav-link" onClick={() => open()}>
        <Icon name="sparkles" size={20} />
        <span>Assistant</span>
      </button>
      <NavLink to="/settings" className="mobile-nav-link">
        <Icon name="settings" size={20} />
        <span>Settings</span>
      </NavLink>
    </nav>
  );
}

/**
 * The app shell shared by every route: the sidebar, the page or studio, and the
 * persistent player. Content pages scroll the window with Lenis; studio routes fill the
 * height between the top of the window and the player, with no page scroll.
 */
export function Layout() {
  const location = useLocation();
  const studioId = /^\/studio\/([^/]+)/.exec(location.pathname)?.[1] ?? null;
  const inStudio = studioId !== null;
  const context = inStudio ? "studio" : "content";
  const mode = useSidebarMode(context);
  const { reducedMotion } = usePreferences();
  const shell = useRef<HTMLDivElement | null>(null);
  const dock = useRef<HTMLDivElement | null>(null);
  useSmoothScroll(!inStudio && !reducedMotion);

  // Opening a studio counts as opening the project, wherever the link came from.
  useEffect(() => {
    if (studioId) markOpened(studioId);
  }, [studioId]);

  // Ctrl+B or Cmd+B cycles the sidebar: expanded, compact, hidden.
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.key.toLowerCase() !== "b" || !(event.ctrlKey || event.metaKey)) return;
      if (event.altKey || event.shiftKey) return;
      const target = event.target;
      if (
        target instanceof HTMLElement &&
        (target.isContentEditable || target.closest("textarea, [contenteditable]"))
      ) {
        return;
      }
      event.preventDefault();
      cycleSidebarMode(context);
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [context]);

  // The player's real height, so pages and the studio leave exactly that much room.
  useEffect(() => {
    const element = dock.current;
    const root = shell.current;
    if (!element || !root) return;
    const observer = new ResizeObserver(() => {
      root.style.setProperty("--dock-h", `${Math.ceil(element.getBoundingClientRect().height)}px`);
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  // Moving to a #library anchor scrolls to the library section.
  useEffect(() => {
    if (!location.hash || inStudio) return;
    const frame = requestAnimationFrame(() => {
      document
        .getElementById(location.hash.slice(1))
        ?.scrollIntoView({ behavior: reducedMotion ? "auto" : "smooth", block: "start" });
    });
    return () => cancelAnimationFrame(frame);
  }, [location.hash, location.pathname, location.search, inStudio, reducedMotion]);

  const showSidebarButton =
    mode === "hidden" ? (
      <Tooltip content="Show sidebar" shortcut={SIDEBAR_SHORTCUT}>
        <IconButton
          icon="panel-left"
          size="sm"
          noTooltip
          label="Show sidebar"
          className="gt-sidebar-toggle"
          onClick={() => setSidebarMode(context, "expanded")}
        />
      </Tooltip>
    ) : undefined;

  return (
    <div className="shell" ref={shell} data-studio={inStudio || undefined} data-sidebar={mode}>
      <a href="#main" className="skip-link">
        Skip to content
      </a>
      <div className="shell-body">
        <Sidebar mode={mode} onToggle={() => cycleSidebarMode(context)} />
        <div className="shell-column">
          {!inStudio && (
            <header className="mobile-bar">
              <Link to="/projects" className="brand" aria-label="Mixsmith, home">
                <BrandMark size={28} />
                <span className="brand-name">Mixsmith</span>
              </Link>
              <ThemeToggle />
            </header>
          )}
          {inStudio ? (
            <main id="main" className="shell-studio" tabIndex={-1}>
              <Outlet />
            </main>
          ) : (
            <motion.main
              id="main"
              key={location.pathname}
              className="page container"
              tabIndex={-1}
              variants={page}
              initial="hidden"
              animate="visible"
            >
              <Outlet />
            </motion.main>
          )}
        </div>
      </div>
      <div className="shell-dock" ref={dock}>
        <GlobalTransport leading={showSidebarButton} />
        <MobileNav />
      </div>
    </div>
  );
}
