"""Working with the version history: list, name, decide, restore, preview, compare, clean up.

``app.services.history`` writes the entries. Nothing here edits a stored state.
"""

import hashlib
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audio.automation import dump_automation, parse_automation
from app.audio.effects import dump_chain, parse_chain
from app.audio.routing import dump, parse_buses, parse_sends
from app.db.types import utcnow
from app.models import (
    AgentConversation,
    AgentExecution,
    AgentMessage,
    AgentRun,
    AudioSession,
    Feedback,
    MasteringSession,
    Project,
    Render,
    SessionRevision,
    Track,
)
from app.schemas.audio import RenderCreate
from app.schemas.revision import (
    CleanupResult,
    LoudnessMatch,
    MetricDelta,
    RevisionComparison,
    RevisionDetail,
    RevisionPreview,
    RevisionRead,
)
from app.services import buses, history, renders, sessions, tracks, workspace

# Integrated loudness under this is silence with noise; matching to it means nothing.
SILENCE_LUFS = -69.0
COMPARED = (
    "integrated_lufs",
    "loudness_range_lu",
    "true_peak_dbtp",
    "crest_factor_db",
    "plr_db",
    "stereo_correlation",
    "clipped_samples",
    "duration_seconds",
)


class MissingOriginalsError(Exception):
    def __init__(self, names: list[str]) -> None:
        self.names = names
        super().__init__(
            "The original audio of "
            + ", ".join(repr(n) for n in names)
            + " can no longer be found, so this version cannot be restored completely"
        )


class VersionConflictError(Exception):
    """The request does not fit the state of the history."""


@dataclass
class History:
    """Everything needed to describe a session's entries, loaded once."""

    project: Project
    session: AudioSession
    rows: list[SessionRevision]  # oldest first
    renders: dict[str, list[Render]]  # by revision id, newest first

    @property
    def current(self) -> SessionRevision | None:
        return self.rows[-1] if self.rows else None

    def branch(self) -> set[str]:
        """Ids on the path from the first entry to the current one."""
        by_id = {row.id: row for row in self.rows}
        found: set[str] = set()
        row = self.current
        while row is not None and row.id not in found:
            found.add(row.id)
            row = by_id.get(row.parent_id) if row.parent_id else None
        return found


def load(db: Session, project: Project, session: AudioSession) -> History:
    history.ensure_baseline(db, session.id)
    db.commit()
    rows = list(
        db.scalars(
            select(SessionRevision)
            .where(SessionRevision.session_id == session.id)
            .order_by(SessionRevision.number)
        )
    )
    by_revision: dict[str, list[Render]] = {}
    for render in db.scalars(
        select(Render)
        .where(Render.session_id == session.id, Render.revision_id.is_not(None))
        .order_by(Render.created_at.desc(), Render.id)
    ):
        assert render.revision_id is not None
        by_revision.setdefault(render.revision_id, []).append(renders.refresh_status(db, render))
    return History(project, session, rows, by_revision)


def _file_exists(project: Project, render: Render) -> bool:
    path = renders.render_file(project, render)
    return path is not None and path.is_file()


def preview_of(project: Project, candidates: list[Render]) -> RevisionPreview:
    """The newest whole-session render that can be played, or why there is none."""
    whole = [r for r in candidates if renders.is_whole_session(r)]
    for render in whole:
        if render.status == "done" and _file_exists(project, render):
            duration = (render.analysis or {}).get("duration_seconds")
            return RevisionPreview(state="ready", render_id=render.id, duration_seconds=duration)
    if not whole:
        return RevisionPreview(state="none")
    newest = whole[0]
    if newest.status in ("queued", "running"):
        return RevisionPreview(state="rendering", render_id=newest.id)
    if newest.status == "failed":
        return RevisionPreview(state="failed", render_id=newest.id, error=newest.error)
    return RevisionPreview(state="missing", render_id=newest.id)


def _values(data: History, row: SessionRevision, branch: set[str]) -> dict[str, Any]:
    numbers = {r.id: r.number for r in data.rows}
    current = data.current
    return {
        "id": row.id,
        "session_id": row.session_id,
        "number": row.number,
        "parent_id": row.parent_id,
        "parent_number": numbers.get(row.parent_id) if row.parent_id else None,
        "kind": row.kind,
        "author": row.author,
        "label": row.label,
        "summary": row.summary,
        "changes": row.changes,
        "explanation": row.explanation,
        "metrics": row.metrics,
        "decision": row.decision,
        "execution_id": row.execution_id,
        "is_current": current is not None and current.id == row.id,
        "on_current_branch": row.id in branch,
        "track_count": len(row.state["tracks"]),
        "preview": preview_of(data.project, data.renders.get(row.id, [])),
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


def describe(data: History, row: SessionRevision) -> RevisionRead:
    return RevisionRead.model_validate(_values(data, row, data.branch()))


def describe_all(data: History, limit: int, offset: int) -> list[RevisionRead]:
    branch = data.branch()
    newest_first = data.rows[::-1][offset : offset + limit]
    return [RevisionRead.model_validate(_values(data, row, branch)) for row in newest_first]


def detail(data: History, row: SessionRevision) -> RevisionDetail:
    return RevisionDetail.model_validate({**_values(data, row, data.branch()), "state": row.state})


def annotate(db: Session, revision: SessionRevision, changes: dict[str, Any]) -> None:
    """Name a version, or accept or reject it. The stored state does not change."""
    if "label" in changes:
        revision.label = changes["label"] or None
    if "decision" in changes:
        revision.decision = changes["decision"]
    db.commit()


# Restore


def _sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _by_request(db: Session, session_id: int, request_id: str | None) -> SessionRevision | None:
    if request_id is None:
        return None
    return db.scalar(
        select(SessionRevision).where(
            SessionRevision.session_id == session_id, SessionRevision.request_id == request_id
        )
    )


def restore(
    db: Session,
    project: Project,
    session: AudioSession,
    revision: SessionRevision,
    *,
    expected_revision: int,
    request_id: str | None = None,
    skip_missing: bool = False,
    author: str = "user",
) -> tuple[SessionRevision, list[str]]:
    """Make a new entry with the state of an older one. Returns it and any missing tracks.

    Later entries stay. Tracks that are not part of the restored state leave the session,
    but their originals stay in originals/, so going forward again works too.
    """
    done = _by_request(db, session.id, request_id)
    if done is not None:
        return done, []
    sessions.check_revision(db, session, expected_revision)
    history.ensure_baseline(db, session.id)
    db.flush()
    current = history.head(db, session.id)
    if current is not None and current.state_hash == revision.state_hash:
        raise VersionConflictError("The session already matches this version")

    state = revision.state
    existing = {track.stored_filename: track for track in session.tracks}
    missing: list[str] = []
    wanted: list[tuple[dict[str, Any], Path]] = []
    for item in state["tracks"]:
        path = tracks.find_original(project, item["stored_filename"])
        if path is None or _sha256(path) != item["sha256"]:
            missing.append(item["name"])
        else:
            wanted.append((item, path))
    if missing and not skip_missing:
        raise MissingOriginalsError(missing)

    # Validate stored chains before anything changes.
    master_effects = dump_chain(parse_chain(state["master"]["effects"]))
    chains = [dump_chain(parse_chain(item["effects"])) for item, _ in wanted]

    restored_buses = dump(parse_buses(state.get("buses")))
    levels = [dump_automation(parse_automation(item.get("automation"))) for item, _ in wanted]
    routing = [dump(parse_sends(item.get("sends"))) for item, _ in wanted]

    title = revision.label or revision.summary
    moved: list[tuple[Path, Path]] = []
    try:
        with history.source(
            author=author,
            kind="restore",
            parent_id=revision.id,
            request_id=request_id,
            summary=f"Restored version {revision.number}: {title}",
        ):
            sessions.bump_revision(db, session, expected_revision)
            folder = tracks.originals_dir(project)
            keep = set()
            for (item, path), chain, sends, automation in zip(
                wanted, chains, routing, levels, strict=True
            ):
                keep.add(item["stored_filename"])
                if path.parent != folder.resolve():
                    target = folder / item["stored_filename"]
                    folder.mkdir(parents=True, exist_ok=True)
                    shutil.move(path, target)
                    moved.append((path, target))
                track = existing.get(item["stored_filename"])
                if track is None:
                    track = Track(**{name: item[name] for name in history.SOURCE_FIELDS})
                    session.tracks.append(track)
                for name in history.SETTING_FIELDS:
                    value = {"effects": chain, "sends": sends, "automation": automation}.get(name)
                    if value is None:
                        value = history.setting(item, name)
                    setattr(track, name, value)
            for stored, track in existing.items():
                if stored not in keep:
                    session.tracks.remove(track)
            session.buses = restored_buses
            buses.drop_missing(session)
            session.master_gain_db = state["master"]["gain_db"]
            session.master_effects = master_effects
            for name, value in state["format"].items():
                setattr(session, name, value)
            project.updated_at = utcnow()
            db.commit()
    except BaseException as exc:
        db.rollback()
        for source, target in moved:
            source.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(target, source)
        if isinstance(exc, sessions.RevisionConflictError):
            # A retry can race the request it repeats.
            done = _by_request(db, session.id, request_id)
            if done is not None:
                return done, []
        raise
    db.expire(session)
    workspace.write_metadata(project)
    created = history.head(db, session.id)
    assert created is not None
    return created, missing


# Previews


def render_preview(
    db: Session, project: Project, session: AudioSession, data: History, revision: SessionRevision
) -> Render:
    """Render a version for listening, unless a usable or running preview already exists."""
    preview = preview_of(project, data.renders.get(revision.id, []))
    if preview.state in ("ready", "rendering"):
        render = db.get(Render, preview.render_id)
        if render is not None:
            return render
    return renders.create_revision_render(
        db, project, session, revision, RenderCreate(kind="preview")
    )


def _mentioned_text(db: Session, project: Project) -> str:
    """Everything in which a render id may appear: conversations and agent results."""
    parts: list[str] = []
    parts += db.scalars(
        select(AgentMessage.content)
        .join(AgentConversation)
        .where(AgentConversation.project_id == project.id)
    )
    for preview in db.scalars(select(AgentRun.preview).where(AgentRun.project_id == project.id)):
        parts.append(f"{preview}")
    for result, steps in db.execute(
        select(AgentExecution.result, AgentExecution.steps).where(
            AgentExecution.project_id == project.id
        )
    ):
        parts.append(f"{result}{steps}")
    return "\n".join(parts)


def cleanup_previews(
    db: Session, project: Project, session: AudioSession, *, dry_run: bool
) -> CleanupResult:
    """Delete generated previews nothing uses. Exports and originals are never touched.

    A preview is kept when it is the one its version plays, has feedback, is the source
    of a master, is shown in a conversation or agent result, or is still rendering.
    """
    data = load(db, project, session)
    used = {
        preview.render_id
        for candidates in data.renders.values()
        if (preview := preview_of(project, candidates)).render_id
    }
    used |= set(
        db.scalars(
            select(Feedback.target_id).where(
                Feedback.project_id == project.id, Feedback.target_type == "render"
            )
        )
    )
    used |= set(
        db.scalars(
            select(MasteringSession.source_render_id).where(
                MasteringSession.project_id == project.id,
                MasteringSession.source_render_id.is_not(None),
            )
        )
    )
    mentioned = _mentioned_text(db, project)
    doomed: list[tuple[Render, Path | None]] = []
    for render in db.scalars(
        select(Render).where(Render.session_id == session.id, Render.kind == "preview")
    ):
        if render.status in ("queued", "running") or render.id in used or render.id in mentioned:
            continue
        doomed.append((render, renders.render_file(project, render)))
    files = [path for _, path in doomed if path is not None and path.is_file()]
    result = CleanupResult(
        dry_run=dry_run,
        render_ids=[render.id for render, _ in doomed],
        files=len(files),
        bytes=sum(path.stat().st_size for path in files),
    )
    if not dry_run:
        for render, _ in doomed:
            renders.delete_render(db, project, render)
    return result


# Comparison


def loudness_match(a: dict[str, Any] | None, b: dict[str, Any] | None) -> LoudnessMatch:
    """How far to turn the louder version down, from measured integrated loudness.

    Only ever attenuates, so matched playback cannot clip.
    """
    if a is None or b is None:
        side = "A" if a is None else "B"
        return LoudnessMatch(available=False, reason=f"Version {side} has not been measured yet")
    la, lb = a.get("integrated_lufs"), b.get("integrated_lufs")
    if la is None or lb is None or la < SILENCE_LUFS or lb < SILENCE_LUFS:
        silent = "A" if la is None or la < SILENCE_LUFS else "B"
        return LoudnessMatch(
            available=False, reason=f"Version {silent} is silent or too short to measure"
        )
    difference = float(lb) - float(la)
    return LoudnessMatch(
        available=True, attenuate="b" if difference >= 0 else "a", db=round(abs(difference), 2)
    )


def compare(data: History, a: SessionRevision, b: SessionRevision) -> RevisionComparison:
    lines, _ = history.diff(a.state, b.state)
    metrics = []
    for name in COMPARED:
        va, vb = (a.metrics or {}).get(name), (b.metrics or {}).get(name)
        delta = None if va is None or vb is None else round(vb - va, 3)
        metrics.append(MetricDelta(name=name, a=va, b=vb, delta=delta))
    read_a, read_b = describe(data, a), describe(data, b)
    not_ready = [side for side, r in (("A", read_a), ("B", read_b)) if r.preview.state != "ready"]
    return RevisionComparison(
        a=read_a,
        b=read_b,
        changes=lines,
        metrics=metrics,
        playable=not not_ready,
        reason=f"Render a preview of version {' and '.join(not_ready)} first"
        if not_ready
        else None,
        loudness_match=loudness_match(a.metrics, b.metrics),
    )
