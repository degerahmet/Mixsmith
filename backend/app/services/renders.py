"""Offline renders of a session, run on the audio worker pool.

Creating a render snapshots the session (tracks, offsets, chains, master bus) into the
render row and queues the job. The worker renders from that snapshot, not the live
session, so edits made while it runs do not change the result.
"""

import contextlib
import logging
import os
import re
from pathlib import Path
from typing import Any, cast

from sqlalchemy.orm import Session, selectinload

from app.audio import analysis, io, mixer
from app.audio.automation import parse_automation
from app.audio.effects import parse_chain
from app.audio.routing import Bus, parse_buses, parse_sends
from app.audio.types import AudioBuffer, AudioError
from app.db.session import SessionLocal
from app.db.types import utcnow
from app.models import AudioSession, Project, Render, SessionRevision
from app.schemas.audio import RenderCreate
from app.schemas.project import ProjectSettings
from app.services import history, jobs, sessions, tracks, workspace

logger = logging.getLogger(__name__)

FOLDER_FOR_KIND = {"preview": "previews", "export": "exports"}
EXTENSIONS = {"wav": ".wav", "flac": ".flac", "aiff": ".aiff"}
INTERRUPTED = "Interrupted: the server stopped before this render finished"
CANCELLED = "Cancelled"

# Renders asked to stop while running. The mixer cannot be interrupted, so the worker
# checks before it writes and before it reports the file as done.
_cancel_requested: set[str] = set()


class RenderCancelledError(Exception):
    pass


def render_folder(project: Project, render: Render) -> Path:
    return workspace.workspace_path(project) / FOLDER_FOR_KIND[render.kind]


def render_file(project: Project, render: Render) -> Path | None:
    if render.file_name is None:
        return None
    folder = render_folder(project, render)
    path = (folder / render.file_name).resolve()
    if path.parent != folder.resolve():
        raise workspace.WorkspaceError(f"Render file {render.file_name!r} is outside {folder}")
    return path


def is_whole_session(render: Render) -> bool:
    """From time zero to the end, so it can stand for the version it was rendered from."""
    return render.start_seconds == 0 and render.duration_seconds is None


def snapshot(project: Project, session: AudioSession) -> dict[str, Any]:
    """Everything a render needs, as plain JSON."""
    return {
        "session": {"id": session.id, "name": session.name},
        "tracks": [
            {
                "id": track.id,
                "name": track.name,
                "stored_filename": track.stored_filename,
                "start_offset_seconds": track.start_offset_seconds,
                "gain_db": track.gain_db,
                "pan": track.pan,
                "mute": track.mute,
                "solo": track.solo,
                "effects": track.effects,
                "output_bus": track.output_bus,
                "sends": track.sends or [],
                "automation": track.automation or [],
            }
            for track in session.tracks
        ],
        "buses": session.buses or [],
        "master": {"gain_db": session.master_gain_db, "effects": session.master_effects},
    }


def create_render(
    db: Session,
    project: Project,
    session: AudioSession,
    options: RenderCreate,
    *,
    expected_revision: int | None = None,
    mix: dict[str, Any] | None = None,
    mix_revision: int | None = None,
) -> Render:
    """Save a queued render and hand it to the worker pool.

    ``mix`` renders an earlier ``snapshot()`` of this session instead of its current
    settings (the "before" side of an assistant preview); ``mix_revision`` is the revision
    it was taken at.

    With ``expected_revision``, refuse to render if the session changed since the caller
    read it, so the file matches the settings the caller looked at.
    """
    sessions.check_revision(db, session, expected_revision)
    db.refresh(session)
    history.ensure_baseline(db, session.id)
    db.flush()
    if mix is None:
        current = history.head(db, session.id)
        mix, mix_revision = snapshot(project, session), session.revision
    else:
        current = history.at_revision(db, session.id, mix_revision) if mix_revision else None
    return _queue(
        db,
        project,
        session,
        options,
        mix=mix,
        session_revision=mix_revision,
        revision_id=current.id if current else None,
    )


def create_revision_render(
    db: Session,
    project: Project,
    session: AudioSession,
    revision: SessionRevision,
    options: RenderCreate,
) -> Render:
    """Render an entry of the version history as it was, without touching the live session.

    Renders are deterministic, so this also regenerates a preview whose file was deleted.
    """
    state = revision.state
    return _queue(
        db,
        project,
        session,
        options,
        mix={
            "session": {"id": session.id, "name": session.name},
            "tracks": state["tracks"],
            "buses": state.get("buses", []),
            "master": state["master"],
        },
        session_revision=revision.number,
        revision_id=revision.id,
        sample_rate=state["format"]["sample_rate"],
        bit_depth=state["format"]["bit_depth"],
    )


def _queue(
    db: Session,
    project: Project,
    session: AudioSession,
    options: RenderCreate,
    *,
    mix: dict[str, Any],
    session_revision: int | None,
    revision_id: str | None,
    sample_rate: int | None = None,
    bit_depth: int | None = None,
) -> Render:
    project_settings = ProjectSettings.model_validate(project.settings or {})
    render = Render(
        session_id=session.id,
        kind=options.kind,
        status="queued",
        format=options.format or project_settings.export_format,
        sample_rate=options.sample_rate or sample_rate or session.sample_rate,
        bit_depth=options.bit_depth or bit_depth or session.bit_depth,
        channels=options.channels,
        start_seconds=options.start_seconds,
        duration_seconds=options.duration_seconds,
        tail_seconds=options.tail_seconds,
        worker_pid=os.getpid(),
        session_revision=session_revision,
        revision_id=revision_id,
        mix=mix,
    )
    db.add(render)
    db.commit()
    db.refresh(render)
    jobs.submit(render.id, run_render, render.id)
    return render


def cancel_render(db: Session, render: Render) -> bool:
    """Stop a render of this process. True if it was still queued or running."""
    if render.status not in ("queued", "running") or not jobs.is_active(render.id):
        return False
    if jobs.cancel(render.id):
        render.status = "failed"
        render.error = CANCELLED
        render.finished_at = utcnow()
        db.commit()
    else:
        _cancel_requested.add(render.id)
    return True


def _check_cancelled(render_id: str) -> None:
    if render_id in _cancel_requested:
        raise RenderCancelledError(CANCELLED)


def _owner_gone(render: Render) -> bool:
    """True if the process that owns the render can no longer be running it.

    The API and the MCP server are separate processes sharing one database, so a render
    queued by one is not in the other's job table. Only this process's own renders are
    judged by the job table; another process's render is interrupted once that process
    has exited.
    """
    pid = render.worker_pid
    if pid is None or pid == os.getpid():
        return not jobs.is_active(render.id)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    return False


def refresh_status(db: Session, render: Render) -> Render:
    """Mark renders that were queued or running in a server process that has since exited."""
    if render.status in ("queued", "running") and _owner_gone(render):
        db.refresh(render)
        if render.status in ("queued", "running") and _owner_gone(render):
            render.status = "failed"
            render.error = INTERRUPTED
            render.finished_at = utcnow()
            db.commit()
    return render


def _file_name(render: Render) -> str:
    name = re.sub(r"[^A-Za-z0-9_-]+", "-", str(render.mix["session"]["name"])).strip("-")
    stamp = render.created_at.strftime("%Y%m%d-%H%M%S")
    return (
        f"{(name or 'mix')[:60]}-{render.kind}-{stamp}-{render.id[:8]}{EXTENSIONS[render.format]}"
    )


def wait_for(db: Session, render: Render, timeout: float) -> Render:
    """Wait up to ``timeout`` seconds for a render of this process to finish, then reload it."""
    if timeout > 0:
        with contextlib.suppress(TimeoutError):
            jobs.wait(render.id, timeout=timeout)
    db.refresh(render)
    return refresh_status(db, render)


def mix_down(
    project: Project,
    session: AudioSession,
    *,
    start_seconds: float = 0.0,
    duration_seconds: float | None = None,
) -> tuple[AudioBuffer, int]:
    """Render the live session in memory (stereo, session rate) without writing a file."""
    mix_tracks, master, buses = build_mix(project, snapshot(project, session))
    options = mixer.RenderOptions(
        sample_rate=session.sample_rate,
        channels=2,
        start_seconds=start_seconds,
        duration_seconds=duration_seconds,
    )
    return mixer.render(mix_tracks, master, options, buses=buses), session.sample_rate


def build_mix(
    project: Project, mix: dict[str, Any]
) -> tuple[list[mixer.MixTrack], mixer.MasterBus, list[Bus]]:
    """The mixer's input. Snapshots made before buses existed have none."""
    mix_tracks = []
    for item in mix["tracks"]:
        path = tracks.find_original(project, item["stored_filename"])
        if path is None:
            raise AudioError(f"The original file of {item['name']!r} is missing")
        mix_tracks.append(
            mixer.MixTrack(
                path=path,
                name=item["name"],
                start_offset_seconds=item["start_offset_seconds"],
                gain_db=item["gain_db"],
                pan=item["pan"],
                mute=item["mute"],
                solo=item["solo"],
                effects=tuple(parse_chain(item["effects"])),
                key=item["stored_filename"],
                output_bus=item.get("output_bus"),
                sends=tuple(parse_sends(item.get("sends"))),
                automation=tuple(parse_automation(item.get("automation"))),
            )
        )
    master = mixer.MasterBus(
        gain_db=mix["master"]["gain_db"], effects=tuple(parse_chain(mix["master"]["effects"]))
    )
    return mix_tracks, master, parse_buses(mix.get("buses"))


def run_render(render_id: str) -> None:
    """Worker entry point: render, write, analyze, and record the outcome."""
    with SessionLocal() as db:
        render = db.get(
            Render,
            render_id,
            options=[selectinload(Render.session).selectinload(AudioSession.project)],
        )
        if render is None:
            return
        project = render.session.project
        render.status = "running"
        render.started_at = utcnow()
        db.commit()
        target: Path | None = None
        try:
            mix_tracks, master, buses = build_mix(project, render.mix)
            options = mixer.RenderOptions(
                sample_rate=render.sample_rate,
                channels=render.channels,
                start_seconds=render.start_seconds,
                duration_seconds=render.duration_seconds,
                tail_seconds=render.tail_seconds,
            )
            _check_cancelled(render_id)
            audio = mixer.render(mix_tracks, master, options, buses=buses)
            _check_cancelled(render_id)
            render.file_name = _file_name(render)
            target = render_file(project, render)
            assert target is not None
            io.write(
                target,
                audio,
                render.sample_rate,
                file_format=cast(io.WriteFormat, render.format),
                bit_depth=cast(io.WriteBitDepth, render.bit_depth),
            )
            written, rate = io.load(target)
            render.analysis = analysis.analyze(written, rate).model_dump(mode="json")
            _check_cancelled(render_id)
            render.status = "done"
            if is_whole_session(render) and render.revision_id is not None:
                revision = db.get(SessionRevision, render.revision_id)
                if revision is not None:
                    revision.metrics = history.compact_metrics(render)
        except Exception as exc:
            if not isinstance(exc, RenderCancelledError):
                logger.exception("Render %s failed", render_id)
            if target is not None:
                target.unlink(missing_ok=True)
            render.file_name = None
            render.status = "failed"
            render.analysis = None
            render.error = str(exc) or exc.__class__.__name__
        finally:
            _cancel_requested.discard(render_id)
        render.finished_at = utcnow()
        try:
            db.commit()
        except Exception:
            # The project was deleted while rendering; nothing left to record.
            logger.warning("Could not save the result of render %s", render_id, exc_info=True)


def delete_render(db: Session, project: Project, render: Render) -> None:
    """Delete a render and its file. Renders are derived audio, so nothing goes to trash."""
    path = render_file(project, render)
    db.delete(render)
    db.commit()
    if path is not None:
        path.unlink(missing_ok=True)
