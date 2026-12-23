"""Mastering sessions, candidates, and exports.

A mastering session freezes one source (a session's mix, a finished render, or an imported
stereo file), measures it, and holds editable settings. Candidates are rendered versions of
it; exports are delivery files made from a candidate. The audio work is in
``app.audio.mastering``; this module stores state, runs jobs, and checks files.

Rules that hold everywhere:

- Source files are only read. Results go to previews/mastering/ and exports/.
- A candidate stores the exact settings that produced it, so an export renders again from
  the source at full precision instead of converting a preview.
- Heavy jobs run one after another on a single audio worker, whatever the queue length.
- Files are written under a temporary name and only then renamed.
"""

import hashlib
import logging
import os
import re
import shutil
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal, cast

from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.audio import analysis, dsp, io, mastering, mixer, premaster, waveform
from app.audio.effects import Effect, GainEffect, LimiterEffect
from app.audio.mastering import (
    BasicControls,
    ChainStage,
    MasteringCancelledError,
    MasteringConfig,
    MasteringProfile,
    MasteringTargets,
    ReferenceOptions,
    StageName,
)
from app.audio.premaster import PremasterReport
from app.audio.types import AudioBuffer, AudioError, to_db
from app.db.session import SessionLocal
from app.db.types import utcnow
from app.models import (
    AudioSession,
    MasteringCandidate,
    MasteringExport,
    MasteringSession,
    Project,
    Render,
    Track,
)
from app.services import jobs, mastering_profiles, references, renders, sessions, tracks, workspace

logger = logging.getLogger(__name__)

FOLDER = "mastering"
MAX_HISTORY = 50
MAX_ALTERNATIVES = 3
MAX_ACTIVE_CANDIDATES = 6
# Longest region preview, and how much audio before it settles compressors and filters.
MAX_REGION_SECONDS = 60.0
PRE_ROLL_SECONDS = 10.0
INTERRUPTED = "Interrupted: the server stopped before this finished"
EXPORT_EXTENSIONS = {"wav": ".wav", "flac": ".flac", "mp3": ".mp3"}
ExportFormatName = Literal["wav", "flac", "mp3"]
_ACTIVE = ("queued", "running")
_SPACE_MARGIN = 64 << 20
_STARTED = utcnow()


class MasteringError(ValueError):
    """The request cannot be carried out; the message says what to change."""


class MasteringConflictError(Exception):
    """The settings or the source changed, or the item is not in a state that allows this."""


# Paths


def folder(project: Project, item: MasteringSession) -> Path:
    return workspace.workspace_path(project) / "previews" / FOLDER / item.id


def _inside(base: Path, name: str) -> Path:
    path = (base / name).resolve()
    if path.parent != base.resolve():
        raise workspace.WorkspaceError(f"File {name!r} is outside {base}")
    return path


def mix_file(project: Project, item: MasteringSession) -> Path:
    return folder(project, item) / "source.wav"


def candidate_file(project: Project, candidate: MasteringCandidate) -> Path | None:
    if candidate.file_name is None:
        return None
    return _inside(folder(project, candidate.mastering), candidate.file_name)


def export_file(project: Project, export: MasteringExport) -> Path:
    return _inside(workspace.workspace_path(project) / "exports", export.file_name)


def _need_space(path: Path, bytes_needed: int) -> None:
    path.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(path).free
    if free < bytes_needed + _SPACE_MARGIN:
        raise AudioError(
            f"Not enough disk space: about {(bytes_needed + _SPACE_MARGIN) >> 20} MB is needed "
            f"and {free >> 20} MB is free. Free some space and try again."
        )


# Reading state


def report_of(item: MasteringSession) -> PremasterReport:
    if item.source_analysis is None:
        raise MasteringConflictError("The source has not been analyzed yet")
    return PremasterReport.model_validate(item.source_analysis)


def config_of(item: MasteringSession) -> MasteringConfig:
    if item.config is None:
        raise MasteringConflictError(
            item.error or "The mastering session is still being prepared. Try again shortly."
        )
    return MasteringConfig.model_validate(item.config)


def staleness(db: Session, item: MasteringSession) -> str | None:
    """Why the source is out of date, or None while it is current."""
    if item.source_kind == "track":
        if item.source_track_id is None or db.get(Track, item.source_track_id) is None:
            return "The source track was removed from the project."
        return None
    if item.source_session_id is None:
        return None
    current = sessions.current_revision(db, item.source_session_id)
    if current is None:
        return "The source mix was deleted."
    if item.source_revision is not None and current != item.source_revision:
        return (
            f"The mix changed after this master was started (revision {item.source_revision}, "
            f"now {current}). Start a new master to include the changes."
        )
    return None


def _gone(row: MasteringSession | MasteringCandidate | MasteringExport) -> bool:
    """True if the process that owns unfinished work can no longer be running it."""
    if row.status not in (*_ACTIVE, "preparing"):
        return False
    if row.worker_pid is None:
        return True
    if row.worker_pid == os.getpid():
        # Same process id: only work from before this process started is lost.
        return row.created_at < _STARTED
    try:
        os.kill(row.worker_pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    return False


def refresh(db: Session, item: MasteringSession) -> MasteringSession:
    """Mark work that was running in a server process that has since exited."""
    changed = False
    if _gone(item):
        db.refresh(item)
        if _gone(item):
            item.status, item.error, changed = "failed", INTERRUPTED, True
    for candidate in item.candidates:
        work: list[MasteringCandidate | MasteringExport] = [candidate, *candidate.exports]
        for row in work:
            if _gone(row):
                db.refresh(row)
                if _gone(row):
                    row.status, row.error, changed = "failed", INTERRUPTED, True
                    row.finished_at = utcnow()
    if changed:
        db.commit()
    return item


# The queue: rows are the queue, one drain at a time runs them oldest first.


class _Worker:
    """Runs queued mastering work one item at a time on the shared audio pool.

    A long queue therefore never takes more than one of the pool's threads, so ordinary
    renders keep moving and only one track's buffers are in memory.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pending: list[tuple[Callable[[str], None], str]] = []
        self._running = False

    def busy(self) -> bool:
        with self._lock:
            return self._running

    def submit(self, fn: Callable[[str], None], key: str) -> None:
        with self._lock:
            self._pending.append((fn, key))
            if self._running:
                return
            self._running = True
        jobs.submit("mastering-queue", self._drain)

    def _drain(self) -> None:
        while True:
            with self._lock:
                if not self._pending:
                    self._running = False
                    return
                fn, key = self._pending.pop(0)
            try:
                fn(key)
            except Exception:
                logger.exception("Mastering job %s failed", key)


_worker = _Worker()


def wait_idle(timeout: float = 60.0) -> None:
    """Block until no mastering work is queued or running in this process."""
    deadline = time.monotonic() + timeout
    while _worker.busy():
        if time.monotonic() > deadline:
            raise TimeoutError("Mastering work is still running")
        time.sleep(0.02)


def wait_for[T: MasteringSession | MasteringCandidate | MasteringExport](
    db: Session, row: T, timeout: float
) -> T:
    """Wait up to ``timeout`` seconds for a row to leave the queue, then return it reloaded."""
    deadline = time.monotonic() + timeout
    db.refresh(row)
    while row.status in (*_ACTIVE, "preparing") and time.monotonic() < deadline:
        time.sleep(0.05)
        db.refresh(row)
    return row


# Creating a session


def create(
    db: Session,
    project: Project,
    *,
    name: str | None = None,
    session: AudioSession | None = None,
    render: Render | None = None,
    track: Track | None = None,
    profile: str = "balanced",
    controls: BasicControls | None = None,
    targets: MasteringTargets | None = None,
    reference_file: str | None = None,
    reference_options: ReferenceOptions | None = None,
    expected_revision: int | None = None,
) -> MasteringSession:
    """Start mastering a source. Analysis and the first chain are made in the background."""
    if sum(source is not None for source in (session, render, track)) != 1:
        raise MasteringError("Choose exactly one source: a session, a render, or a track")
    chosen = _profile(profile)
    if reference_file is not None:
        references.reference_path(project, reference_file)
    elif profile == "reference_match":
        raise MasteringError("The reference match profile needs a reference track")
    item = MasteringSession(
        project_id=project.id,
        name=name or "",
        status="preparing",
        reference_file=reference_file,
        reference_options=(reference_options or ReferenceOptions()).model_dump(),
        profile=chosen.model_dump(mode="json"),
        controls=(controls or BasicControls()).model_dump(),
        history=[],
        worker_pid=os.getpid(),
    )
    if session is not None:
        sessions.check_revision(db, session, expected_revision)
        db.refresh(session)
        if not session.tracks:
            raise MasteringError("The session has no tracks. Import audio first.")
        item.source_kind, item.source_session_id = "session", session.id
        item.source_revision = session.revision
        # The snapshot, not the live session, is rendered, so later edits do not leak in.
        item.source_info = {
            "mix": renders.snapshot(project, session),
            "sample_rate": session.sample_rate,
        }
        title = session.name
    elif render is not None:
        path = renders.render_file(project, render)
        if render.status != "done" or path is None or not path.is_file():
            raise MasteringError("The render has no finished file")
        if render.start_seconds or render.duration_seconds is not None:
            raise MasteringError("The render covers only part of the song. Render all of it.")
        item.source_kind, item.source_render_id = "render", render.id
        item.source_session_id, item.source_revision = render.session_id, render.session_revision
        title = render.session.name
    else:
        assert track is not None
        if track.channels > 2:
            raise MasteringError("Mastering needs a mono or stereo file")
        item.source_kind, item.source_track_id = "track", track.id
        title = track.name
    item.name = name or f"{title} master"[:200]
    db.add(item)
    db.commit()
    requested = targets.model_dump() if targets is not None else None
    _worker.submit(lambda key: _prepare(key, requested), item.id)
    return item


def _profile(name: str) -> MasteringProfile:
    found = mastering_profiles.get(name)
    if found is None:
        raise MasteringError(f"There is no mastering profile named {name!r}")
    return found


def _source_path(db: Session, project: Project, item: MasteringSession) -> Path:
    if item.source_kind == "session":
        path = mix_file(project, item)
    elif item.source_kind == "render":
        render = db.get(Render, item.source_render_id) if item.source_render_id else None
        found = renders.render_file(project, render) if render is not None else None
        if found is None:
            raise AudioError("The source render was deleted. Start a new master.")
        path = found
    else:
        track = db.get(Track, item.source_track_id) if item.source_track_id else None
        if track is None:
            raise AudioError("The source track was removed. Start a new master.")
        path = tracks.track_path(project, track)
    if not path.is_file():
        raise AudioError("The source audio file is missing. Start a new master.")
    return path


def source_path(db: Session, project: Project, item: MasteringSession) -> Path:
    return _source_path(db, project, item)


def source_playback(db: Session, project: Project, item: MasteringSession) -> Path:
    """The source as a file browsers can play: imported originals may be AIFF or MP3."""
    if item.source_kind == "track":
        track = db.get(Track, item.source_track_id) if item.source_track_id else None
        if track is None:
            raise AudioError("The source track was removed. Start a new master.")
        return tracks.playback_file(project, track)
    return _source_path(db, project, item)


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def _load_source(db: Session, project: Project, item: MasteringSession) -> tuple[AudioBuffer, int]:
    path = _source_path(db, project, item)
    expected = (item.source_info or {}).get("sha256")
    if expected is not None and _digest(path) != expected:
        raise AudioError("The source file changed on disk since it was analyzed. Start again.")
    audio, rate = io.load(path)
    premaster.check_input(audio)
    return audio, rate


def reference_report(project: Project, file_name: str) -> PremasterReport:
    """The premaster report of a reference track, cached by content and analysis version."""
    path = references.reference_path(project, file_name)
    stat = path.stat()
    key = hashlib.sha256(
        f"{path.name}:{stat.st_size}:{stat.st_mtime_ns}:{premaster.ANALYSIS_VERSION}".encode()
    ).hexdigest()[:32]
    cache = (
        workspace.workspace_path(project)
        / "previews"
        / references.CACHE_DIR
        / f"premaster-{key}.json"
    )
    try:
        return PremasterReport.model_validate_json(cache.read_text("utf-8"))
    except (OSError, ValueError):
        pass
    audio, rate = io.load(path)
    if audio.shape[0] > 2:
        audio = dsp.to_channels(audio, 2)
    report = premaster.analyze(audio, rate)
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(report.model_dump_json(), encoding="utf-8")
    return report


def measure_source(
    project: Project,
    *,
    session: AudioSession | None = None,
    render: Render | None = None,
    track: Track | None = None,
) -> tuple[str, PremasterReport]:
    """Measure a possible source without creating anything. Returns its name and report."""
    if session is not None:
        if not session.tracks:
            raise MasteringError("The session has no tracks. Import audio first.")
        mix_tracks, master, buses = renders.build_mix(project, renders.snapshot(project, session))
        rate = session.sample_rate
        audio = mixer.render(mix_tracks, master, mixer.RenderOptions(sample_rate=rate), buses=buses)
        return session.name, premaster.analyze(audio, rate)
    if render is not None:
        path = renders.render_file(project, render)
        if render.status != "done" or path is None or not path.is_file():
            raise MasteringError("The render has no finished file")
        audio, rate = io.load(path)
        return path.name, premaster.analyze(audio, rate)
    if track is None:
        raise MasteringError("Choose a session, a render, or a track")
    audio, rate = io.load(tracks.track_path(project, track))
    return track.name, premaster.analyze(audio, rate)


def _prepare(mastering_id: str, targets: dict[str, Any] | None) -> None:
    with SessionLocal() as db:
        item = db.get(MasteringSession, mastering_id)
        if item is None:
            return
        project = db.get(Project, item.project_id)
        assert project is not None
        try:
            if item.source_kind == "session":
                info = item.source_info or {}
                mix_tracks, master, buses = renders.build_mix(project, info["mix"])
                audio = mixer.render(
                    mix_tracks,
                    master,
                    mixer.RenderOptions(sample_rate=info["sample_rate"]),
                    buses=buses,
                )
                premaster.check_input(audio)
                target = mix_file(project, item)
                _need_space(target.parent, audio.nbytes)
                io.write(target, audio, info["sample_rate"], bit_depth=32)
                del audio
            path = _source_path(db, project, item)
            facts = io.probe(path)
            audio, rate = io.load(path)
            report = premaster.analyze(audio, rate)
            if facts.format == "mp3":
                report.warnings.append(
                    "The source is a lossy MP3. Mastering cannot bring back what encoding removed."
                )
            info = {**(item.source_info or {}), **facts.model_dump(), "sha256": _digest(path)}
            item.source_info = info
            item.source_analysis = report.model_dump(mode="json")
            item.config = _generate(
                project, item, MasteringTargets.model_validate(targets) if targets else None
            ).model_dump(mode="json")
            item.status = "ready"
        except Exception as exc:
            _log_failure("prepare", mastering_id, exc)
            item.status = "failed"
            item.error = _message(exc)
        _commit(db, mastering_id)


def _message(exc: Exception) -> str:
    if isinstance(exc, MemoryError):
        return "There was not enough memory. Close other apps, or stop the local AI model."
    return str(exc) or exc.__class__.__name__


def _log_failure(what: str, key: str, exc: Exception) -> None:
    if isinstance(exc, AudioError | references.ReferenceError):
        logger.info("Mastering %s %s stopped: %s", what, key, exc)
    else:
        logger.exception("Mastering %s %s failed", what, key)


def _commit(db: Session, key: str) -> None:
    try:
        db.commit()
    except Exception:
        # The project or session was deleted while the job ran; nothing left to record.
        logger.warning("Could not save the result of mastering job %s", key, exc_info=True)
        db.rollback()


def _generate(
    project: Project, item: MasteringSession, targets: MasteringTargets | None
) -> MasteringConfig:
    profile = mastering.apply_controls(
        MasteringProfile.model_validate(item.profile), BasicControls.model_validate(item.controls)
    )
    reference = reference_report(project, item.reference_file) if item.reference_file else None
    return mastering.build_config(
        report_of(item),
        profile,
        targets=targets,
        reference=reference,
        reference_options=ReferenceOptions.model_validate(item.reference_options),
    )


def _kept_targets(
    project: Project, item: MasteringSession, draft: MasteringSession
) -> MasteringTargets:
    """The current targets, except those that the change from ``item`` to ``draft`` moves.

    A target set by hand survives unrelated edits: warmth does not touch the loudness
    target, but the loudness control and a profile with another loudness do.
    """
    old = _generate(project, item, None).targets.model_dump()
    new = _generate(project, draft, None).targets.model_dump()
    current = config_of(item).targets.model_dump()
    moved = {key: value for key, value in new.items() if value != old[key]}
    return MasteringTargets.model_validate({**current, **moved})


def as_profile(item: MasteringSession, name: str, description: str) -> MasteringProfile:
    """The session's profile with its controls and targets mixed in, under a new name."""
    profile = mastering.apply_controls(
        MasteringProfile.model_validate(item.profile), BasicControls.model_validate(item.controls)
    )
    changes: dict[str, Any] = {"name": name, "description": description}
    if item.config is not None:
        targets = config_of(item).targets
        changes["true_peak_ceiling_db"] = targets.true_peak_dbtp
        changes["max_limiter_reduction_db"] = targets.max_limiter_reduction_db
        if targets.integrated_lufs is not None:
            changes["target_lufs"] = targets.integrated_lufs
    return MasteringProfile.model_validate({**profile.model_dump(), **changes})


# Changing settings


def _snapshot(item: MasteringSession) -> dict[str, Any]:
    return {
        "profile": item.profile,
        "controls": item.controls,
        "reference_file": item.reference_file,
        "reference_options": item.reference_options,
        "config": item.config,
    }


def _save(
    db: Session,
    item: MasteringSession,
    changes: dict[str, Any],
    expected_revision: int | None,
    *,
    remember: bool = True,
) -> MasteringSession:
    """Apply changes and bump the revision in one conditional UPDATE."""
    history = [*item.history, _snapshot(item)][-MAX_HISTORY:] if remember else None
    based_on = expected_revision if expected_revision is not None else item.revision
    values: dict[str, Any] = {**changes, "revision": based_on + 1, "updated_at": utcnow()}
    if history is not None:
        values["history"] = history
    done = db.execute(
        update(MasteringSession)
        .where(MasteringSession.id == item.id, MasteringSession.revision == based_on)
        .values(**values)
        .returning(MasteringSession.id)
        .execution_options(synchronize_session=False)
    ).first()
    if done is None:
        db.rollback()
        db.refresh(item)
        raise MasteringConflictError(
            f"The mastering settings are at revision {item.revision}, not {based_on}: they "
            "changed since you read them. Read them again, then retry."
        )
    db.commit()
    db.refresh(item)
    return item


def generate(
    db: Session,
    project: Project,
    item: MasteringSession,
    *,
    profile: str | None = None,
    controls: BasicControls | None = None,
    targets: MasteringTargets | None = None,
    reference_file: str | None = None,
    clear_reference: bool = False,
    reference_options: ReferenceOptions | None = None,
    expected_revision: int | None = None,
) -> MasteringSession:
    """Build a new chain from the source's measurements. Replaces manual chain edits."""
    config_of(item)
    before = _snapshot(item)
    changes: dict[str, Any] = {}
    if profile is not None:
        changes["profile"] = _profile(profile).model_dump(mode="json")
    if controls is not None:
        changes["controls"] = controls.model_dump()
    if reference_options is not None:
        changes["reference_options"] = reference_options.model_dump()
    if reference_file is not None:
        references.reference_path(project, reference_file)
        changes["reference_file"] = reference_file
    elif clear_reference:
        changes["reference_file"] = None
    if (
        changes.get("profile", item.profile)["name"] == "reference_match"
        and changes.get("reference_file", item.reference_file) is None
    ):
        raise MasteringError("The reference match profile needs a reference track")
    draft = MasteringSession(**{**before, **changes}, source_analysis=item.source_analysis)
    if targets is None:
        targets = _kept_targets(project, item, draft)
    changes["config"] = _generate(project, draft, targets).model_dump(mode="json")
    return _save(db, item, changes, expected_revision)


def _config_from(data: dict[str, Any]) -> MasteringConfig:
    try:
        return MasteringConfig.model_validate(data)
    except ValidationError as exc:
        error = exc.errors()[0]
        where = ".".join(str(part) for part in error["loc"])
        message = str(error["msg"]).removeprefix("Value error, ")
        raise MasteringError(f"{where}: {message}" if where else message) from exc


def set_config(
    db: Session, item: MasteringSession, config: MasteringConfig, expected_revision: int | None
) -> MasteringSession:
    config_of(item)
    return _save(db, item, {"config": config.model_dump(mode="json")}, expected_revision)


def set_targets(
    db: Session, item: MasteringSession, changes: dict[str, Any], expected_revision: int | None
) -> MasteringSession:
    data = config_of(item).model_dump(mode="json")
    data["targets"] = {**data["targets"], **changes}
    if "true_peak_dbtp" in changes and data["chain"] and data["chain"][-1]["stage"] == "limiting":
        data["chain"][-1]["effect"]["ceiling_db"] = changes["true_peak_dbtp"]
    return set_config(db, item, _config_from(data), expected_revision)


def _find(config: MasteringConfig, effect_id: str) -> int:
    for index, stage in enumerate(config.chain):
        if stage.id == effect_id:
            return index
    known = ", ".join(stage.id for stage in config.chain) or "none"
    raise MasteringError(f"There is no effect {effect_id!r} in the chain (effects: {known})")


def update_effect(
    db: Session,
    item: MasteringSession,
    effect_id: str,
    changes: dict[str, Any],
    expected_revision: int | None,
) -> MasteringSession:
    config = config_of(item)
    index = _find(config, effect_id)
    data = config.model_dump(mode="json")
    current = data["chain"][index]["effect"]
    if changes.get("type", current["type"]) != current["type"]:
        raise MasteringError("An effect's type cannot change; remove it and add a new one")
    data["chain"][index]["effect"] = {**current, **changes}
    return set_config(db, item, _config_from(data), expected_revision)


def add_effect(
    db: Session,
    item: MasteringSession,
    effect: Effect,
    stage: StageName,
    position: int | None,
    expected_revision: int | None,
) -> MasteringSession:
    config = config_of(item)
    has_limiter = bool(config.chain) and config.chain[-1].stage == "limiting"
    end = len(config.chain) - (1 if has_limiter and stage != "limiting" else 0)
    index = end if position is None else position
    if not 0 <= index <= end:
        raise MasteringError(f"Position must be between 0 and {end}; the final limiter stays last")
    chain = [*config.chain]
    if effect.type == "sidechain":
        raise MasteringError("A sidechain works on tracks of a mix, not on a master")
    chain.insert(index, ChainStage(stage=stage, effect=effect, reason="Added by hand."))
    data = {**config.model_dump(mode="json"), "chain": [s.model_dump(mode="json") for s in chain]}
    return set_config(db, item, _config_from(data), expected_revision)


def remove_effect(
    db: Session, item: MasteringSession, effect_id: str, expected_revision: int | None
) -> MasteringSession:
    data = config_of(item).model_dump(mode="json")
    data["chain"].pop(_find(config_of(item), effect_id))
    return set_config(db, item, _config_from(data), expected_revision)


def reorder(
    db: Session, item: MasteringSession, order: list[str], expected_revision: int | None
) -> MasteringSession:
    data = config_of(item).model_dump(mode="json")
    by_id = {stage["id"]: stage for stage in data["chain"]}
    if sorted(order) != sorted(by_id):
        raise MasteringError("List every effect id of the chain exactly once")
    data["chain"] = [by_id[effect_id] for effect_id in order]
    return set_config(db, item, _config_from(data), expected_revision)


def reset_effect(
    db: Session,
    project: Project,
    item: MasteringSession,
    effect_id: str,
    expected_revision: int | None,
) -> MasteringSession:
    """Put one effect back to the settings the engine generates for this source."""
    config = config_of(item)
    index = _find(config, effect_id)
    wanted = config.chain[index]
    kind = (wanted.stage, wanted.effect.type)
    # Several effects may share a stage and type: match them in order.
    same = [s.id for s in config.chain if (s.stage, s.effect.type) == kind].index(effect_id)
    fresh = _generate(project, item, config.targets).chain
    found = [s for s in fresh if (s.stage, s.effect.type) == kind]
    if same >= len(found):
        raise MasteringError("This effect was added by hand, so there is nothing to reset it to")
    chain = [*config.chain]
    chain[index] = found[same].model_copy(update={"id": effect_id})
    return set_config(db, item, config.model_copy(update={"chain": chain}), expected_revision)


def undo(db: Session, item: MasteringSession, expected_revision: int | None) -> MasteringSession:
    """Go back to the settings before the latest change. Candidates are kept."""
    if not item.history:
        raise MasteringConflictError("There is nothing to undo")
    previous = item.history[-1]
    changes = {**previous, "history": item.history[:-1]}
    return _save(db, item, changes, expected_revision, remember=False)


def rename(db: Session, item: MasteringSession, name: str) -> MasteringSession:
    item.name = name
    db.commit()
    return item


# Candidates


def _title(name: str) -> str:
    return "EQ" if name == "eq" else name[:1].upper() + name[1:].replace("_", " ")


def _explain(config: MasteringConfig) -> str:
    lines = [f"Profile: {_title(config.profile)}."]
    for stage in config.chain:
        if stage.effect.enabled:
            lines.append(f"{_title(stage.effect.type)}: {stage.reason or 'Set by hand.'}")
        else:
            lines.append(f"{_title(stage.effect.type)}: bypassed.")
    return "\n".join(lines)


def create_candidate(
    db: Session,
    item: MasteringSession,
    *,
    name: str | None = None,
    start_seconds: float | None = None,
    duration_seconds: float | None = None,
    config: MasteringConfig | None = None,
    expected_revision: int | None = None,
) -> MasteringCandidate:
    """Queue a render of the current settings (or ``config``). Earlier ones are kept."""
    chosen = config or config_of(item)
    if expected_revision is not None and expected_revision != item.revision:
        raise MasteringConflictError(
            f"The mastering settings are at revision {item.revision}, not {expected_revision}"
        )
    active = [c for c in item.candidates if c.status in _ACTIVE]
    if len(active) >= MAX_ACTIVE_CANDIDATES:
        raise MasteringConflictError(
            f"{len(active)} candidates are already waiting. Cancel one or let them finish."
        )
    if duration_seconds is not None:
        length = report_of(item).base.duration_seconds
        start = start_seconds or 0.0
        if start >= length:
            raise MasteringError(f"The region starts after the end of the track ({length:.1f} s)")
        if not 1.0 <= duration_seconds <= MAX_REGION_SECONDS:
            raise MasteringError(f"A region preview lasts 1 to {MAX_REGION_SECONDS:g} seconds")
        start_seconds, duration_seconds = start, min(duration_seconds, length - start)
    elif start_seconds:
        raise MasteringError("Give a duration for a region preview")
    full = sum(1 for c in item.candidates if c.duration_seconds is None)
    label = name or (
        "Region preview" if duration_seconds is not None else f"{_title(chosen.profile)} {full + 1}"
    )
    candidate = MasteringCandidate(
        mastering_id=item.id,
        name=label[:200],
        status="queued",
        start_seconds=start_seconds,
        duration_seconds=duration_seconds,
        source_revision=item.source_revision,
        settings_revision=item.revision,
        config=chosen.model_dump(mode="json"),
        explanation=_explain(chosen),
        worker_pid=os.getpid(),
    )
    item.candidates.append(candidate)
    db.commit()
    _worker.submit(_run_candidate, candidate.id)
    return candidate


ALTERNATIVES: dict[str, str] = {
    "dynamic": "Natural and dynamic",
    "balanced": "Balanced",
    "loud": "Louder and denser",
}


def create_alternatives(
    db: Session, project: Project, item: MasteringSession, profiles: list[str] | None = None
) -> list[MasteringCandidate]:
    """Queue up to three versions with different profiles, rendered one after another."""
    names = list(dict.fromkeys(profiles or list(ALTERNATIVES)))
    if not 1 <= len(names) <= MAX_ALTERNATIVES:
        raise MasteringError(f"Ask for 1 to {MAX_ALTERNATIVES} different profiles")
    if any(name == "reference_match" for name in names) and item.reference_file is None:
        raise MasteringError("The reference match profile needs a reference track")
    config_of(item)
    configs = []
    for name in names:
        draft = MasteringSession(**_snapshot(item), source_analysis=item.source_analysis)
        draft.profile = _profile(name).model_dump(mode="json")
        configs.append((name, _generate(project, draft, _kept_targets(project, item, draft))))
    waiting = sum(1 for c in item.candidates if c.status in _ACTIVE)
    if waiting + len(configs) > MAX_ACTIVE_CANDIDATES:
        raise MasteringConflictError("Too many candidates are waiting. Let them finish first.")
    return [
        create_candidate(db, item, name=ALTERNATIVES.get(name, name), config=config)
        for name, config in configs
    ]


def _checker(
    db: Session, row: MasteringCandidate | MasteringExport, deadline: float
) -> Callable[[], None]:
    """A check that raises when the user cancelled (from any process) or time ran out."""
    model = type(row)
    key = row.id

    def check() -> None:
        wanted = db.scalar(select(model.cancel_requested).where(model.id == key))
        if wanted is None or wanted:
            raise MasteringCancelledError
        if time.monotonic() > deadline:
            raise AudioError("Processing took too long and was stopped")

    return check


def _timeout(seconds_of_audio: float) -> float:
    # Generous: processing normally runs many times faster than real time.
    return 120.0 + 5.0 * seconds_of_audio


def _start(db: Session, row: MasteringCandidate | MasteringExport) -> bool:
    if row.cancel_requested or row.status != "queued":
        row.status, row.finished_at = "cancelled", utcnow()
        _commit(db, row.id)
        return False
    row.status, row.stage = "running", "loading"
    db.commit()
    return True


def _finish(
    db: Session,
    row: MasteringCandidate | MasteringExport,
    written: Path | None,
    exc: Exception | None,
) -> None:
    row.stage = None
    row.finished_at = utcnow()
    if exc is None:
        row.status = "done"
    else:
        if written is not None:
            written.unlink(missing_ok=True)
        if isinstance(exc, MasteringCancelledError):
            row.status = "cancelled"
        else:
            _log_failure("job", row.id, exc)
            row.status, row.error = "failed", _message(exc)
    _commit(db, row.id)


def _region_config(config: MasteringConfig, report: PremasterReport) -> MasteringConfig:
    """Fix the limiter gain for a region from full-track numbers, since a short excerpt's
    own loudness says nothing about the track's. An estimate, and labelled as one."""
    if not config.chain or not isinstance(config.chain[-1].effect, LimiterEffect):
        return config
    loud, target = report.base.loudness.integrated_lufs, config.targets.integrated_lufs
    if config.chain[-1].stage != "limiting" or loud is None or target is None:
        return config
    trims = sum(
        s.effect.gain_db
        for s in config.chain
        if isinstance(s.effect, GainEffect) and s.effect.enabled
    )
    room = config.targets.true_peak_dbtp - (report.base.levels.true_peak_dbtp + trims)
    gain = min(target - loud - trims, room + config.targets.max_limiter_reduction_db)
    last = config.chain[-1]
    effect = config.chain[-1].effect.model_copy(
        update={"input_gain_db": round(max(-24.0, min(24.0, gain)), 2)}
    )
    return config.model_copy(
        update={"chain": [*config.chain[:-1], last.model_copy(update={"effect": effect})]}
    )


def _run_candidate(candidate_id: str) -> None:
    with SessionLocal() as db:
        candidate = db.get(MasteringCandidate, candidate_id)
        if candidate is None or not _start(db, candidate):
            return
        item = candidate.mastering
        project = db.get(Project, item.project_id)
        assert project is not None
        began = time.monotonic()
        source = report_of(item)
        target = folder(project, item) / f"{candidate.id}.flac"
        written: Path | None = None
        failure: Exception | None = None

        def stage(name: str) -> None:
            check()
            candidate.stage = name
            db.commit()

        check = _checker(db, candidate, began + _timeout(source.base.duration_seconds))
        try:
            audio, rate = _load_source(db, project, item)
            config = MasteringConfig.model_validate(candidate.config)
            region = candidate.duration_seconds is not None
            skip = 0
            if region:
                start = round((candidate.start_seconds or 0.0) * rate)
                stop = start + round((candidate.duration_seconds or 0.0) * rate)
                first = max(0, start - round(PRE_ROLL_SECONDS * rate))
                skip = start - first
                # A short look past the end gives the limiter its look-ahead.
                excerpt = audio[:, first : stop + rate // 10].copy()
                length = min(stop, audio.shape[1]) - start
                audio = excerpt
                config = _region_config(config, source)
            stage("processing")
            result = mastering.render_master(
                audio, rate, config, adjust_loudness=not region, check=check
            )
            del audio
            out = result.audio[:, skip : skip + length] if region else result.audio
            stage("writing")
            _need_space(target.parent, out.shape[0] * out.shape[1] * 3)
            written = target
            io.write(target, out, rate, file_format="flac", bit_depth=24)
            reductions, loudness = result.gain_reduction, result.loudness
            config = result.config
            del out, result
            stage("measuring")
            # Measure the file, not the buffer, so what is reported is what plays.
            decoded, decoded_rate = io.load(target)
            report = premaster.analyze(decoded, decoded_rate)
            check()
            candidate.config = config.model_dump(mode="json")
            candidate.analysis = report.model_dump(mode="json")
            candidate.gain_reduction = [g.model_dump(mode="json") for g in reductions]
            candidate.loudness = loudness.model_dump(mode="json")
            if not region:
                candidate.evaluation = mastering.evaluate(
                    source, report, config.targets, reductions
                ).model_dump(mode="json")
            candidate.file_name = target.name
            candidate.processing_seconds = round(time.monotonic() - began, 2)
        except Exception as exc:
            failure = exc
            candidate.file_name = None
        _finish(db, candidate, written, failure)


def cancel(db: Session, row: MasteringCandidate | MasteringExport) -> None:
    """Ask a queued or running job to stop. It stops at the next processing step."""
    if row.status not in _ACTIVE:
        raise MasteringConflictError(f"This is already {row.status}")
    row.cancel_requested = True
    db.commit()


def is_stale(item: MasteringSession, candidate: MasteringCandidate) -> bool:
    """True if the settings changed after this candidate was requested."""
    return candidate.settings_revision != item.revision


def _deliverable(db: Session, candidate: MasteringCandidate, *, accept_stale: bool) -> None:
    if candidate.status != "done" or candidate.evaluation is None:
        raise MasteringConflictError(
            "Only a finished, full-length candidate can be finalized or exported"
        )
    evaluation = mastering.Evaluation.model_validate(candidate.evaluation)
    if evaluation.status == "failed":
        failed = [f.message for f in evaluation.findings if f.status == "failed"]
        raise MasteringConflictError("This candidate failed a check: " + " ".join(failed))
    stale = staleness(db, candidate.mastering)
    if stale is not None and not accept_stale:
        raise MasteringConflictError(f"{stale} Set accept_stale to use this version anyway.")


def finalize(
    db: Session, candidate: MasteringCandidate, *, accept_stale: bool = False
) -> MasteringCandidate:
    """Mark the version the user accepted. One per mastering session."""
    _deliverable(db, candidate, accept_stale=accept_stale)
    for other in candidate.mastering.candidates:
        other.finalized_at = utcnow() if other.id == candidate.id else None
    db.commit()
    return candidate


def delete_candidate(db: Session, project: Project, candidate: MasteringCandidate) -> None:
    """Delete a candidate and its preview. Files already exported stay in exports/."""
    if candidate.status in _ACTIVE or any(e.status in _ACTIVE for e in candidate.exports):
        raise MasteringConflictError("Cancel the running work first")
    path = candidate_file(project, candidate)
    db.delete(candidate)
    db.commit()
    if path is not None:
        path.unlink(missing_ok=True)


def delete(db: Session, project: Project, item: MasteringSession) -> None:
    """Delete a mastering session and its previews. Sources and exports stay."""
    if item.status == "preparing" or any(
        c.status in _ACTIVE or any(e.status in _ACTIVE for e in c.exports) for c in item.candidates
    ):
        raise MasteringConflictError("Wait for the running work, or cancel it first")
    path = folder(project, item)
    db.delete(item)
    db.commit()
    shutil.rmtree(path, ignore_errors=True)


# Exports


def _export_name(project: Project, wanted: str | None, fallback: str, extension: str) -> str:
    base = (wanted or fallback).strip()
    if "/" in base or "\\" in base or "\x00" in base:
        raise MasteringError("Give a file name without folders; exports go to exports/")
    stem = re.sub(r"\.(wav|flac|mp3)$", "", base, flags=re.IGNORECASE)
    stem = re.sub(r"[^\w .()-]+", "_", stem).strip(" ._-")[:120] or "master"
    target = workspace.workspace_path(project) / "exports"
    name, number = f"{stem}{extension}", 2
    while (target / name).exists():
        name, number = f"{stem} ({number}){extension}", number + 1
    return name


def create_export(
    db: Session,
    project: Project,
    candidate: MasteringCandidate,
    *,
    file_format: ExportFormatName = "wav",
    sample_rate: int | None = None,
    bit_depth: int | None = 24,
    file_name: str | None = None,
    tags: dict[str, str] | None = None,
    accept_stale: bool = False,
) -> MasteringExport:
    """Queue a delivery file. The candidate is rendered again from the source for it."""
    _deliverable(db, candidate, accept_stale=accept_stale)
    source_rate = report_of(candidate.mastering).base.sample_rate
    rate = sample_rate or source_rate
    if file_format == "mp3":
        if not io.mp3_supported():
            raise MasteringError("This installation cannot write MP3 files. Use WAV or FLAC.")
        if rate not in (32_000, 44_100, 48_000):
            if sample_rate is not None:
                raise MasteringError("MP3 supports 44.1 and 48 kHz here")
            rate = 48_000 if source_rate % 48_000 == 0 else 44_100
        bit_depth = None
    elif bit_depth is None:
        bit_depth = 24
    elif file_format == "flac" and bit_depth == 32:
        raise MasteringError("FLAC holds 16 or 24 bits. Use WAV for 32-bit float.")
    export = MasteringExport(
        candidate_id=candidate.id,
        status="queued",
        format=file_format,
        sample_rate=rate,
        bit_depth=bit_depth,
        file_name=_export_name(
            project, file_name, candidate.mastering.name, EXPORT_EXTENSIONS[file_format]
        ),
        tags=tags or {},
        worker_pid=os.getpid(),
    )
    # Queued exports have no file yet, so their names must be avoided as well.
    taken = {
        name
        for name in db.scalars(
            select(MasteringExport.file_name)
            .join(MasteringCandidate)
            .join(MasteringSession)
            .where(MasteringSession.project_id == project.id, MasteringExport.status.in_(_ACTIVE))
        )
    }
    if export.file_name in taken:
        stem = Path(export.file_name).stem
        export.file_name = (
            f"{stem} {candidate.id[:6]}-{len(taken) + 1}" + (EXPORT_EXTENSIONS[file_format])
        )
    candidate.exports.append(export)
    db.commit()
    _worker.submit(_run_export, export.id)
    return export


def _run_export(export_id: str) -> None:
    with SessionLocal() as db:
        export = db.get(MasteringExport, export_id)
        if export is None or not _start(db, export):
            return
        candidate = export.candidate
        item = candidate.mastering
        project = db.get(Project, item.project_id)
        assert project is not None
        source = report_of(item)
        written: Path | None = None
        failure: Exception | None = None
        warnings: list[str] = []
        check = _checker(db, export, time.monotonic() + _timeout(source.base.duration_seconds))

        def stage(name: str) -> None:
            check()
            export.stage = name
            db.commit()

        try:
            audio, rate = _load_source(db, project, item)
            config = MasteringConfig.model_validate(candidate.config)
            ceiling = config.targets.true_peak_dbtp
            stage("processing")
            out = mastering.render_master(
                audio, rate, config, adjust_loudness=False, check=check
            ).audio
            del audio
            if export.sample_rate != rate:
                stage("resampling")
                out = dsp.resample(out, rate, export.sample_rate)
                over = to_db(dsp.true_peak(out, export.sample_rate)) - ceiling
                if over > 0.01:
                    # Resampling moves peaks a little; a small trim keeps the ceiling.
                    out = dsp.apply_gain(out, -over)
                    warnings.append(
                        f"Turned down by {over:.2f} dB so the resampled file stays under "
                        f"{ceiling:g} dBTP."
                    )
            stage("writing")
            target = export_file(project, export)
            _need_space(
                target.parent, out.shape[0] * out.shape[1] * ((export.bit_depth or 16) // 8)
            )
            if target.exists():
                raise AudioError(f"{target.name} already exists. Export again with another name.")
            written = target
            if export.format == "mp3":
                io.write_mp3(target, out, export.sample_rate, tags=export.tags)
            else:
                io.write(
                    target,
                    out,
                    export.sample_rate,
                    file_format=cast(io.WriteFormat, export.format),
                    bit_depth=cast(io.WriteBitDepth, export.bit_depth),
                    tags=export.tags,
                )
            del out
            stage("verifying")
            warnings.extend(_verify(export, target, source, ceiling))
            export.warnings = warnings
        except Exception as exc:
            failure = exc
        _finish(db, export, written, failure)


def _verify(
    export: MasteringExport, path: Path, source: PremasterReport, ceiling: float
) -> list[str]:
    """Read the encoded file back, check it, and record its measurements."""
    facts = io.probe(path)
    audio, rate = io.load(path)
    report = premaster.analyze(audio, rate)
    lossy = export.format == "mp3"
    drift = abs(report.base.duration_seconds - source.base.duration_seconds)
    if facts.sample_rate != export.sample_rate:
        raise AudioError(f"The file has the wrong sample rate ({facts.sample_rate} Hz)")
    if not lossy and facts.bit_depth != export.bit_depth:
        raise AudioError(f"The file has the wrong bit depth ({facts.bit_depth})")
    # MP3 frames may pad the end by a few milliseconds.
    if drift > (0.1 if lossy else 0.002):
        raise AudioError(f"The file's length differs from the source by {drift:.3f} s")
    peak = report.base.levels.true_peak_dbtp
    over = peak - ceiling
    warnings = []
    if over > mastering.TRUE_PEAK_TOLERANCE_DB:
        if not lossy:
            raise AudioError(f"The file's true peak ({peak:.2f} dBTP) is over the ceiling")
        warnings.append(
            f"MP3 encoding raised the true peak to {peak:.2f} dBTP, {over:.2f} dB over the "
            "ceiling. Use a lower ceiling if that matters for this file."
        )
    export.verification = {
        "sample_rate": facts.sample_rate,
        "bit_depth": facts.bit_depth,
        "channels": facts.channels,
        "duration_seconds": report.base.duration_seconds,
        "integrated_lufs": report.base.loudness.integrated_lufs,
        "true_peak_dbtp": peak,
        "sample_peak_dbfs": report.base.levels.sample_peak_dbfs,
        "clipped_samples": report.base.clipping.clipped_samples,
        "file_size": path.stat().st_size,
        "sha256": _digest(path),
    }
    return warnings


# Waveforms, comparison, and the report


def cached_waveform(path: Path, cache: Path, buckets: int) -> waveform.WaveformPeaks:
    try:
        peaks = waveform.WaveformPeaks.model_validate_json(cache.read_text("utf-8"))
    except (OSError, ValueError):
        audio, rate = io.load(path)
        peaks = waveform.peaks(audio, rate)
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(peaks.model_dump_json(), encoding="utf-8")
    return waveform.downsample(peaks, buckets)


def candidate_report(candidate: MasteringCandidate) -> PremasterReport:
    if candidate.analysis is None:
        raise MasteringConflictError("The candidate has no measurements yet")
    return PremasterReport.model_validate(candidate.analysis)


def compare(
    candidate: MasteringCandidate, other: MasteringCandidate | None
) -> analysis.ComparisonReport:
    """How ``candidate`` differs from ``other``, or from its source."""
    for row in (candidate, other):
        if row is not None and row.duration_seconds is not None:
            raise MasteringConflictError("Region previews cannot be compared with full tracks")
    base = candidate_report(other) if other is not None else report_of(candidate.mastering)
    return analysis.compare(base.base, candidate_report(candidate).base)


def evaluation_report(
    db: Session, project: Project, candidate: MasteringCandidate
) -> dict[str, Any]:
    """Everything about one candidate as plain JSON, for inspection and reproduction."""
    item = candidate.mastering
    source, master = report_of(item), candidate_report(candidate)
    config = MasteringConfig.model_validate(candidate.config)
    reference = None
    if item.reference_file:
        try:
            measured = reference_report(project, item.reference_file)
            reference = mastering.compare_reference(master, measured).model_dump(mode="json")
        except (references.ReferenceError, AudioError) as exc:
            reference = {"unavailable": str(exc)}
    info = {k: v for k, v in (item.source_info or {}).items() if k != "mix"}
    return {
        "format": "mixsmith.mastering-report",
        "format_version": 1,
        "candidate": {"id": candidate.id, "name": candidate.name},
        "source": {
            **info,
            "kind": item.source_kind,
            "revision": candidate.source_revision,
            "stale": staleness(db, item),
            "warnings": source.warnings,
        },
        "profile": config.profile,
        "configuration": config.model_dump(mode="json"),
        "explanation": candidate.explanation,
        "before": source.model_dump(mode="json", exclude={"timeline", "slices"}),
        "after": master.model_dump(mode="json", exclude={"timeline", "slices"}),
        # Named for what it is: the master compared with its own source.
        "changes": mastering.compare_reference(master, source).model_dump(
            mode="json", exclude={"recommendations", "source_lufs", "reference_lufs"}
        ),
        "loudness_control": candidate.loudness,
        "gain_reduction": candidate.gain_reduction,
        "evaluation": candidate.evaluation,
        "reference_comparison": reference,
        "processing_seconds": candidate.processing_seconds,
        "covers_full_track": candidate.duration_seconds is None,
        "note": "These are technical measurements. Listen before you decide.",
    }


def list_sessions(db: Session, project: Project) -> list[MasteringSession]:
    rows = db.scalars(
        select(MasteringSession)
        .where(MasteringSession.project_id == project.id)
        .order_by(MasteringSession.created_at.desc())
    )
    return [refresh(db, row) for row in rows]


def get(db: Session, project: Project, mastering_id: str) -> MasteringSession | None:
    row = db.scalar(
        select(MasteringSession).where(
            MasteringSession.id == mastering_id, MasteringSession.project_id == project.id
        )
    )
    return refresh(db, row) if row is not None else None


def get_candidate(db: Session, project: Project, candidate_id: str) -> MasteringCandidate | None:
    row = db.scalar(
        select(MasteringCandidate)
        .join(MasteringSession)
        .where(MasteringCandidate.id == candidate_id, MasteringSession.project_id == project.id)
    )
    if row is not None:
        refresh(db, row.mastering)
    return row


def get_export(db: Session, project: Project, export_id: str) -> MasteringExport | None:
    row = db.scalar(
        select(MasteringExport)
        .join(MasteringCandidate)
        .join(MasteringSession)
        .where(MasteringExport.id == export_id, MasteringSession.project_id == project.id)
    )
    if row is not None:
        refresh(db, row.candidate.mastering)
    return row
