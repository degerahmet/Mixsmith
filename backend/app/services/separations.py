"""Vocal separation jobs: one track in, a vocal and an instrumental track out.

Jobs run one at a time on a pool of their own. The source track keeps its file and settings
and is muted in the same change that adds the two new tracks, so the mix does not get
louder, and one step back in the version history undoes everything.
"""

import logging
import os
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audio import io, separation
from app.audio.automation import parse_automation
from app.audio.routing import parse_sends
from app.audio.types import AudioError
from app.db.session import SessionLocal
from app.db.types import utcnow
from app.models import AudioSession, Project, Separation, Track
from app.services import history, jobs, tracks, workspace

logger = logging.getLogger(__name__)

INTERRUPTED = "Interrupted: the server stopped before the separation finished"
ACTIVE = ("queued", "running")
# Free space to leave on the disk.
DISK_MARGIN_BYTES = 200 * (1 << 20)

# Jobs of this process: running, asked to stop, and the worker of the running one.
_running: set[str] = set()
_cancel_requested: set[str] = set()
_processes: dict[str, "subprocess.Popen[str]"] = {}
# Jobs adding their tracks to the project. That is one short step, and too late to stop.
_saving: set[str] = set()
_stop_lock = threading.Lock()


class SeparationCancelledError(Exception):
    pass


class SeparationBusyError(Exception):
    """This track is already being separated."""


def create(db: Session, project: Project, track: Track) -> Separation:
    """Queue a separation. Raises AudioError if it cannot work, before anything starts."""
    problem = separation.problem()
    if problem:
        raise separation.SeparationUnavailableError(f"{problem}. Run: {separation.setup_command()}")
    if track.duration_seconds > separation.MAX_SECONDS:
        raise AudioError(
            f"Only files up to {separation.MAX_SECONDS // 60} minutes can be separated"
        )
    if any(job.track_id == track.id and job.status in ACTIVE for job in listing(db, track.session)):
        raise SeparationBusyError(f"{track.name} is already being separated")
    _check_disk(project, track)
    job = Separation(
        session_id=track.session_id,
        track_id=track.id,
        track_name=track.name,
        status="queued",
        model=separation.model_info().name,
        worker_pid=os.getpid(),
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    jobs.submit(job.id, run, job.id, pool="separation")
    return job


def _check_disk(project: Project, track: Track) -> None:
    channels = min(track.channels, 2)
    stems = 2 * track.frames * channels * 4
    # The stems are written once to a temporary folder and once into the project.
    needed = 2 * stems + DISK_MARGIN_BYTES
    free = shutil.disk_usage(workspace.workspace_path(project)).free
    if free < needed:
        raise AudioError(
            f"Not enough disk space: separating {track.name} needs about "
            f"{needed // (1 << 20)} MB, and {free // (1 << 20)} MB is free"
        )


def listing(db: Session, session: AudioSession) -> list[Separation]:
    """A session's separations, newest first, with interrupted ones marked."""
    rows = db.scalars(
        select(Separation)
        .where(Separation.session_id == session.id)
        .order_by(Separation.created_at.desc())
    )
    return [refresh_status(db, job) for job in rows]


def refresh_status(db: Session, job: Separation) -> Separation:
    if job.status in ACTIVE and jobs.owner_gone(job.id, job.worker_pid):
        db.refresh(job)
        if job.status in ACTIVE and jobs.owner_gone(job.id, job.worker_pid):
            job.status, job.error, job.finished_at = "failed", INTERRUPTED, utcnow()
            db.commit()
    return job


def cancel(db: Session, job: Separation) -> bool:
    """Stop a separation of this process. False if it has finished or is saving."""
    if job.status not in ACTIVE or not jobs.is_active(job.id):
        return False
    if jobs.cancel(job.id):
        job.status, job.finished_at = "cancelled", utcnow()
        db.commit()
        return True
    return _stop(job.id)


def _stop(job_id: str) -> bool:
    with _stop_lock:
        if job_id in _saving:
            return False
        _cancel_requested.add(job_id)
    process = _processes.get(job_id)
    if process is not None:
        process.kill()
    return True


def _begin_saving(job_id: str) -> None:
    """Either an accepted stop wins here, or later stops are refused. Never both."""
    with _stop_lock:
        _check_cancelled(job_id)
        _saving.add(job_id)


def shutdown() -> None:
    """Stop at once, so the server does not wait minutes to exit. Jobs that never started
    are marked as interrupted the next time they are listed."""
    jobs.abandon("separation")
    for job_id in list(_running):
        _stop(job_id)


def _check_cancelled(job_id: str) -> None:
    if job_id in _cancel_requested:
        raise SeparationCancelledError


def run(job_id: str) -> None:
    """Worker entry point: separate, import both stems, mute the source."""
    with SessionLocal() as db:
        job = db.get(Separation, job_id)
        if job is None:
            return
        job.status, job.started_at = "running", utcnow()
        db.commit()
        status, error = "done", None
        _running.add(job_id)
        try:
            _separate(db, job)
        except Exception as exc:
            db.rollback()
            if job_id in _cancel_requested:
                status = "cancelled"
            else:
                logger.exception("Separation %s failed", job_id)
                status, error = "failed", str(exc) or exc.__class__.__name__
        finally:
            _running.discard(job_id)
            _cancel_requested.discard(job_id)
            _saving.discard(job_id)
            _processes.pop(job_id, None)
        try:
            job.status, job.error, job.finished_at = status, error, utcnow()
            db.commit()
        except Exception:
            # The project was deleted meanwhile; nothing left to record.
            logger.warning("Could not save the result of separation %s", job_id, exc_info=True)


def _separate(db: Session, job: Separation) -> None:
    track = _source(db, job)
    project = track.session.project
    audio, rate = io.load(tracks.track_path(project, track))
    # Release the read transaction: the model runs for minutes.
    db.commit()

    def started(process: "subprocess.Popen[str]") -> None:
        _processes[job.id] = process
        _check_cancelled(job.id)

    def progress(value: float) -> None:
        job.progress = value
        db.commit()

    vocals, instrumental = separation.separate(audio, rate, on_progress=progress, on_start=started)
    del audio
    _processes.pop(job.id, None)
    _check_cancelled(job.id)

    # Settings may have changed while the model ran, and the track may be gone.
    db.expire_all()
    track = _source(db, job)
    session = track.session
    with tempfile.TemporaryDirectory(prefix="mixsmith-stems-") as folder:
        stem = Path(tracks.safe_filename(track.source_filename)).stem
        uploads = []
        streams = []
        try:
            for role, buffer in (("vocals", vocals), ("instrumental", instrumental)):
                path = Path(folder, f"{stem}-{role}.wav")
                # Float, because a stem can peak above the source it was taken from.
                io.write(path, buffer, rate, bit_depth=32)
                streams.append(path.open("rb"))
                uploads.append(
                    tracks.Upload(
                        filename=path.name,
                        stream=streams[-1],
                        # The part comes first: long names are cut off in the channel list.
                        name=f"{role.capitalize()} ({track.name[:180]})",
                        role=role,
                        start_offset_seconds=track.start_offset_seconds,
                        gain_db=track.gain_db,
                        pan=track.pan,
                        mute=track.mute,
                        solo=track.solo,
                        output_bus=track.output_bus,
                        sends=parse_sends(track.sends),
                        automation=parse_automation(track.automation),
                    )
                )
            _begin_saving(job.id)
            with history.source(summary=f"Separated the vocals of {track.name}"):
                # Part of the same transaction as the import.
                track.mute = True
                imported, _warnings = tracks.import_tracks(db, project, session, uploads)
        finally:
            for stream in streams:
                stream.close()
    job.vocals_track_id, job.instrumental_track_id = (item.id for item in imported)
    job.progress = 1.0


def _source(db: Session, job: Separation) -> Track:
    track = db.get(Track, job.track_id) if job.track_id is not None else None
    if track is None:
        raise AudioError(f"{job.track_name} was removed before the separation finished")
    return track
