import { useQuery } from "@tanstack/react-query";
import { motion } from "motion/react";
import { useRef } from "react";
import { Link } from "react-router";

import { listTracks } from "../../api/audio";
import { getProject } from "../../api/projects";
import type { Project } from "../../api/types";
import { useMasterActivity } from "../../audio/activity";
import { formatTime } from "../../audio/format";
import { lift, spring } from "../../design/motion";
import { formatDate, formatFormat } from "../../format";
import { Icon } from "../ui/Icon";
import { ProjectActions, ProjectContextMenu } from "./ProjectActions";
import { ProjectArtwork } from "./ProjectArtwork";
import { markOpened } from "./recent";
import { useProjectActions } from "./useProjectActions";

function plural(count: number, word: string) {
  return `${count} ${word}${count === 1 ? "" : "s"}`;
}

/**
 * Track count and length of the project's first session (its main mix), read from the
 * same queries the studio uses. Nothing is shown until the real numbers arrive.
 */
function useMainMixSummary(projectId: string) {
  const detail = useQuery({
    queryKey: ["projects", "detail", projectId],
    queryFn: ({ signal }) => getProject(projectId, signal),
    staleTime: 30_000,
  });
  const sessionId = detail.data?.sessions[0]?.id;
  const tracks = useQuery({
    queryKey: ["projects", "detail", projectId, "session", sessionId ?? 0, "tracks"],
    queryFn: ({ signal }) => listTracks(projectId, sessionId!, signal),
    enabled: sessionId !== undefined,
    staleTime: 30_000,
  });
  if (!tracks.data) return null;
  const duration = tracks.data.reduce(
    (end, track) => Math.max(end, track.start_offset_seconds + track.duration_seconds),
    0,
  );
  return { tracks: tracks.data.length, duration };
}

/** Round play button: plays the project's main mix in the global player. */
function QuickPlay({
  project,
  play,
  size = 20,
  className,
}: {
  project: Project;
  play: ReturnType<typeof useProjectActions>["play"];
  size?: number;
  className: string;
}) {
  return (
    <motion.button
      type="button"
      className={className}
      data-playing={play.isPlaying || undefined}
      aria-label={play.isPlaying ? `Pause ${project.name}` : `Play ${project.name}`}
      aria-busy={play.starting || undefined}
      whileTap={{ scale: 0.92 }}
      transition={spring.snappy}
      onClick={(event) => {
        event.preventDefault();
        event.stopPropagation();
        void play.toggle();
      }}
    >
      {play.starting ? (
        <span className="btn-spinner" aria-hidden="true" />
      ) : (
        <Icon name={play.isPlaying ? "pause" : "play"} size={size} />
      )}
    </motion.button>
  );
}

/** Real master levels on the card that is playing; flat and still otherwise. */
function useNowPlayingActivity(active: boolean) {
  const ref = useRef<HTMLElement | null>(null);
  useMasterActivity(ref, active);
  return ref;
}

/** Grid card: artwork, name, and the facts the API really has about the project. */
export function ProjectCard({ project, favorite }: { project: Project; favorite: boolean }) {
  const href = `/studio/${project.id}`;
  const actions = useProjectActions(project, favorite);
  const summary = useMainMixSummary(project.id);
  const activity = useNowPlayingActivity(actions.play.isPlaying);
  return (
    <>
      <ProjectContextMenu actions={actions}>
        <motion.article
          ref={activity}
          className="project-card"
          data-playing={actions.play.isPlaying || undefined}
          data-loaded={actions.play.loaded || undefined}
          variants={lift}
          initial="rest"
          whileHover="hover"
          aria-labelledby={`project-${project.id}-name`}
        >
          <motion.div
            className="project-card-art"
            layoutId={`art-${project.id}`}
            transition={spring.layout}
          >
            <ProjectArtwork id={project.id} />
            <QuickPlay project={project} play={actions.play} className="project-play" />
            {actions.play.isPlaying && (
              <span className="now-playing" aria-label="Now playing" role="img">
                <span />
                <span />
                <span />
              </span>
            )}
            {favorite && (
              <motion.span
                className="project-fav-badge"
                title="Favorite"
                initial={{ scale: 0.4, opacity: 0 }}
                animate={{ scale: 1, opacity: 1 }}
                transition={spring.snappy}
              >
                <Icon name="star" size={14} label="Favorite" />
              </motion.span>
            )}
          </motion.div>
          <div className="project-card-body">
            <div className="project-card-title-row">
              <h3 className="project-name" id={`project-${project.id}-name`}>
                <Link to={href} onClick={() => markOpened(project.id)}>
                  {project.name}
                </Link>
              </h3>
              <ProjectActions project={project} favorite={favorite} actions={actions} />
            </div>
            {project.description && <p className="project-description">{project.description}</p>}
            <p className="project-meta">
              <span>
                Updated <time dateTime={project.updated_at}>{formatDate(project.updated_at)}</time>
              </span>
            </p>
            <p className="project-meta">
              {summary && (
                <>
                  <span className="tag tag-neutral">{plural(summary.tracks, "track")}</span>
                  {summary.duration > 0 && (
                    <span className="tag tag-neutral tech">
                      {formatTime(summary.duration, false)}
                    </span>
                  )}
                </>
              )}
              {project.session_count > 1 && (
                <span className="tag tag-neutral">{plural(project.session_count, "session")}</span>
              )}
              <span className="tag tag-neutral tech">{formatFormat(project.settings)}</span>
            </p>
          </div>
        </motion.article>
      </ProjectContextMenu>
      {actions.extras}
    </>
  );
}

/** List row with the same data and actions, for dense browsing. */
export function ProjectListRow({ project, favorite }: { project: Project; favorite: boolean }) {
  const href = `/studio/${project.id}`;
  const actions = useProjectActions(project, favorite);
  const summary = useMainMixSummary(project.id);
  const activity = useNowPlayingActivity(actions.play.isPlaying);
  return (
    <>
      <ProjectContextMenu actions={actions}>
        <article
          ref={activity}
          className="project-row"
          data-playing={actions.play.isPlaying || undefined}
          aria-labelledby={`project-row-${project.id}-name`}
        >
          <motion.div
            className="project-row-art"
            layoutId={`art-${project.id}`}
            transition={spring.layout}
          >
            <ProjectArtwork id={project.id} size="thumb" />
            <QuickPlay
              project={project}
              play={actions.play}
              size={16}
              className="project-row-play"
            />
          </motion.div>
          <div className="project-row-main">
            <h3 className="project-name" id={`project-row-${project.id}-name`}>
              <Link to={href} onClick={() => markOpened(project.id)}>
                {project.name}
              </Link>
              {favorite && (
                <Icon name="star" size={13} label="Favorite" className="project-row-star" />
              )}
            </h3>
            {project.description && <p className="project-description">{project.description}</p>}
          </div>
          <span className="project-row-cell muted small">
            {summary ? plural(summary.tracks, "track") : plural(project.session_count, "session")}
          </span>
          <span className="project-row-cell muted small tech">
            {summary && summary.duration > 0
              ? formatTime(summary.duration, false)
              : formatFormat(project.settings)}
          </span>
          <time className="project-row-cell muted small" dateTime={project.updated_at}>
            {formatDate(project.updated_at)}
          </time>
          <ProjectActions project={project} favorite={favorite} actions={actions} />
        </article>
      </ProjectContextMenu>
      {actions.extras}
    </>
  );
}
