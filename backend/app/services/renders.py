"""Offline renders of a session, run on the audio worker pool.

Creating a render snapshots the session (tracks, offsets, chains, master bus) into the
render row and queues the job. The worker renders from that snapshot, not the live
session, so edits made while it runs do not change the result.
"""

import logging
import re
from pathlib import Path
from typing import Any, cast

from sqlalchemy.orm import Session, selectinload

from app.audio import analysis, io, mixer
from app.audio.effects import parse_chain
from app.db.session import SessionLocal
from app.db.types import utcnow
from app.models import AudioSession, Project, Render
from app.schemas.audio import RenderCreate
from app.schemas.project import ProjectSettings
from app.services import jobs, tracks, workspace

logger = logging.getLogger(__name__)

FOLDER_FOR_KIND = {"preview": "previews", "export": "exports"}
EXTENSIONS = {"wav": ".wav", "flac": ".flac", "aiff": ".aiff"}
INTERRUPTED = "Interrupted: the server stopped before this render finished"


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
            }
            for track in session.tracks
        ],
        "master": {"gain_db": session.master_gain_db, "effects": session.master_effects},
    }


def create_render(
    db: Session, project: Project, session: AudioSession, options: RenderCreate
) -> Render:
    """Save a queued render and hand it to the worker pool."""
    project_settings = ProjectSettings.model_validate(project.settings or {})
    render = Render(
        session_id=session.id,
        kind=options.kind,
        status="queued",
        format=options.format or project_settings.export_format,
        sample_rate=options.sample_rate or session.sample_rate,
        bit_depth=options.bit_depth or session.bit_depth,
        channels=options.channels,
        start_seconds=options.start_seconds,
        duration_seconds=options.duration_seconds,
        tail_seconds=options.tail_seconds,
        mix=snapshot(project, session),
    )
    db.add(render)
    db.commit()
    db.refresh(render)
    jobs.submit(render.id, run_render, render.id)
    return render


def refresh_status(db: Session, render: Render) -> Render:
    """Mark renders that were queued or running in a server process that has since exited."""
    if render.status in ("queued", "running") and not jobs.is_active(render.id):
        db.refresh(render)
        if render.status in ("queued", "running") and not jobs.is_active(render.id):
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


def build_mix(
    project: Project, mix: dict[str, Any]
) -> tuple[list[mixer.MixTrack], mixer.MasterBus]:
    folder = tracks.originals_dir(project)
    mix_tracks = []
    for item in mix["tracks"]:
        path = (folder / item["stored_filename"]).resolve()
        if path.parent != folder.resolve():
            raise workspace.WorkspaceError("A track file is outside the originals folder")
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
            )
        )
    master = mixer.MasterBus(
        gain_db=mix["master"]["gain_db"], effects=tuple(parse_chain(mix["master"]["effects"]))
    )
    return mix_tracks, master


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
            mix_tracks, master = build_mix(project, render.mix)
            options = mixer.RenderOptions(
                sample_rate=render.sample_rate,
                channels=render.channels,
                start_seconds=render.start_seconds,
                duration_seconds=render.duration_seconds,
                tail_seconds=render.tail_seconds,
            )
            audio = mixer.render(mix_tracks, master, options)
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
            render.status = "done"
        except Exception as exc:
            logger.exception("Render %s failed", render_id)
            if target is not None:
                target.unlink(missing_ok=True)
            render.file_name = None
            render.status = "failed"
            render.error = str(exc) or exc.__class__.__name__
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
