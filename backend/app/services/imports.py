"""Importing existing projects in two steps: inspect, then confirm.

Files wait in DATA_DIR/imports/<id>/ under made-up names until the user confirms or leaves.
Confirming creates a new project, so nothing that exists can change. The files the user
picked are copies from the start; the source project on their disk is never opened for
writing.
"""

import contextlib
import json
import re
import shutil
import time
import uuid
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO, get_args

from sqlalchemy.orm import Session

from app.audio import io
from app.audio.io import AudioInfo
from app.audio.types import AudioBuffer, AudioError
from app.core.config import settings
from app.importers import (
    ableton,
    assets,
    broadcast,
    dawproject,
    plan,
    reaper,
    safe,
    stems,
)
from app.importers.model import (
    Clip,
    Finding,
    ProjectImportError,
    SourceProject,
    SourceTrack,
    check_size,
)
from app.importers.units import MAX_DB, MIN_DB, clamp
from app.models import AudioSession, Project
from app.schemas.audio import MAX_OFFSET_SECONDS
from app.schemas.imports import (
    ImportedFile,
    ImportInspection,
    ImportKind,
    ImportReport,
    ImportResult,
    ImportTrack,
    MissingAsset,
)
from app.schemas.project import ProjectSettings, SampleRate
from app.services import history, projects, tracks, workspace

MAX_FILES = 2_000
STALE_SECONDS = 24 * 3600
_CHUNK = 1 << 20
_MANIFEST = "manifest.json"
_ID = re.compile(r"[0-9a-f]{32}")
PROJECT_SUFFIXES = {".rpp": "reaper", ".dawproject": "dawproject", ".als": "ableton"}
_RATES: tuple[int, ...] = get_args(SampleRate)


class ImportNotFoundError(Exception):
    """The staged import does not exist, or it expired."""


class MissingAudioError(Exception):
    """Audio is missing and the user did not agree to go on without it."""


@dataclass
class Incoming:
    path: str
    stream: BinaryIO


@dataclass
class _Stage:
    id: str
    folder: Path
    # Path as given → file name in the folder.
    files: dict[str, str]

    def file(self, path: str) -> Path:
        return self.folder / self.files[path]

    def save(self) -> None:
        manifest = json.dumps({"files": self.files})
        (self.folder / _MANIFEST).write_text(manifest, encoding="utf-8")


def imports_root() -> Path:
    return settings.data_dir / "imports"


def _open(import_id: str) -> _Stage:
    # The id becomes a folder name, so only our own form is accepted.
    if not _ID.fullmatch(import_id):
        raise ImportNotFoundError
    folder = imports_root() / import_id
    try:
        data = json.loads((folder / _MANIFEST).read_text("utf-8"))
    except (OSError, ValueError) as exc:
        raise ImportNotFoundError from exc
    return _Stage(import_id, folder, data["files"])


def discard(import_id: str) -> None:
    stage = _open(import_id)
    shutil.rmtree(stage.folder, ignore_errors=True)


def remove_stale() -> None:
    """Remove imports that were left without an answer for a day."""
    root = imports_root()
    if not root.is_dir():
        return
    limit = time.time() - STALE_SECONDS
    for folder in root.iterdir():
        if _ID.fullmatch(folder.name) and folder.stat().st_mtime < limit:
            shutil.rmtree(folder, ignore_errors=True)


def create(files: Sequence[Incoming]) -> ImportInspection:
    remove_stale()
    stage = _Stage(uuid.uuid4().hex, Path(), {})
    stage.folder = imports_root() / stage.id
    stage.folder.mkdir(parents=True)
    try:
        _receive(stage, files)
        return _inspect(stage, {})
    except BaseException:
        shutil.rmtree(stage.folder, ignore_errors=True)
        raise


def add_files(
    import_id: str, files: Sequence[Incoming], relink: dict[str, str]
) -> ImportInspection:
    """Add audio that was missing, and inspect again."""
    stage = _open(import_id)
    before = dict(stage.files)
    try:
        _receive(stage, files)
        inspection = _inspect(stage, relink)
    except BaseException:
        stage.files = before
        stage.save()
        _remove_unused(stage)
        raise
    _remove_unused(stage)
    return inspection


def inspect(import_id: str, relink: dict[str, str]) -> ImportInspection:
    return _inspect(_open(import_id), relink)


def _receive(stage: _Stage, files: Sequence[Incoming]) -> None:
    if not files:
        raise ProjectImportError("Choose at least one file")
    limit = settings.max_upload_mb * (1 << 20)
    used = sum(stage.file(path).stat().st_size for path in stage.files)
    for incoming in files:
        path = safe.safe_relative(incoming.path)
        if path is None:
            raise ProjectImportError(f"Unsafe file name: {incoming.path[:100]!r}")
        if safe.is_clutter(path):
            continue
        name = f"{uuid.uuid4().hex}{path.suffix.lower()[:12]}"
        target = stage.folder / name
        with target.open("xb") as out:
            while chunk := incoming.stream.read(_CHUNK):
                used += len(chunk)
                if used > limit:
                    raise ProjectImportError(
                        f"The files are larger than {settings.max_upload_mb} MB together"
                    )
                out.write(chunk)
        if path.suffix.lower() in (".zip", ".dawproject"):
            used += _unpack(stage, path, target, limit - used)
        else:
            # A file that this replaces stays on disk until the whole addition worked.
            stage.files[str(path)] = target.name
        if len(stage.files) > MAX_FILES:
            raise ProjectImportError(f"More than {MAX_FILES} files")
    stage.save()


def _remove_unused(stage: _Stage) -> None:
    """Delete replaced files, and what an addition that failed left behind."""
    used = {_MANIFEST, *stage.files.values()}
    for file in stage.folder.iterdir():
        if file.is_file() and file.name not in used:
            file.unlink(missing_ok=True)


def _unpack(stage: _Stage, path: PurePosixPath, archive: Path, room: int) -> int:
    """Unpack an archive into the stage. Returns the bytes it added."""
    folder = stage.folder / uuid.uuid4().hex
    folder.mkdir()
    is_project = path.suffix.lower() == ".dawproject"
    added = 0
    try:
        for name, file in safe.unpack(archive, folder, room).items():
            if is_project and name == dawproject.PROJECT_FILE:
                # Known by the name of the project from here on.
                name, suffix = str(path), ".xml"
            elif file.suffix not in io.EXTENSIONS and file.suffix not in PROJECT_SUFFIXES:
                # Plugin states, presets, videos, and text are of no use here.
                continue
            elif file.suffix == ".dawproject":
                raise ProjectImportError("Unpack the archive first: it holds a .dawproject file")
            else:
                suffix = file.suffix
            target = stage.folder / f"{uuid.uuid4().hex}{suffix}"
            file.rename(target)
            added += target.stat().st_size
            stage.files[name] = target.name
    finally:
        shutil.rmtree(folder, ignore_errors=True)
        archive.unlink(missing_ok=True)
    if is_project and str(path) not in stage.files:
        raise ProjectImportError(f"{path.name} has no {dawproject.PROJECT_FILE}")
    return added


# Reading what was staged


@dataclass
class _Loaded:
    kind: ImportKind
    name: str
    project: SourceProject
    plan: plan.ImportPlan
    # Reference in the project → path as given.
    found: dict[str, str]
    unclear: dict[str, list[str]]
    files: list[ImportedFile]
    sample_rate: int
    # The project file as given, when there is one.
    document: str | None


def _load(stage: _Stage, relink: dict[str, str]) -> _Loaded:
    documents = [p for p in stage.files if Path(p).suffix.lower() in PROJECT_SUFFIXES]
    if len(documents) > 1:
        # Programs keep older copies of a set in a Backup folder.
        documents = [p for p in documents if "backup" not in p.casefold()] or documents
    if len(documents) > 1:
        names = ", ".join(PurePosixPath(path).name for path in documents[:5])
        raise ProjectImportError(f"Choose one project at a time. Found: {names}")

    infos: dict[str, AudioInfo] = {}
    listed: list[ImportedFile] = []
    for path in sorted(stage.files):
        file = stage.file(path)
        entry = ImportedFile(path=path, size=file.stat().st_size)
        listed.append(entry)
        if path in documents:
            continue
        try:
            info = io.probe(file)
        except AudioError as exc:
            entry.error = str(exc).replace(file.name, PurePosixPath(path).name)
            continue
        infos[path] = info
        entry.duration_seconds = info.duration_seconds
        entry.sample_rate = info.sample_rate
        entry.channels = info.channels

    if documents:
        kind: ImportKind = "project"
        name = PurePosixPath(documents[0]).stem
        project = _read(
            stage.file(documents[0]), PROJECT_SUFFIXES[Path(documents[0]).suffix.lower()]
        )
    else:
        if not infos:
            reason = next((entry.error for entry in listed if entry.error), None)
            raise ProjectImportError(reason or "There is no audio in these files")
        kind = "mix" if len(infos) == 1 else "stems"
        name = _common_name(list(infos))
        project = _stems_project(stage, infos)
    check_size(project)
    references = [clip.asset for track in project.tracks for clip in track.clips]
    found, unclear = assets.resolve(references, infos, relink)
    # A file that was found but cannot be read counts as missing.
    result = plan.build(project, found, infos)
    return _Loaded(
        kind=kind,
        name=re.sub(r"[_\s]+", " ", name).strip()[:200] or "Imported project",
        project=project,
        plan=result,
        found=found,
        unclear=unclear,
        files=listed,
        sample_rate=_session_rate(project, [infos[path] for path in found.values()]),
        document=documents[0] if documents else None,
    )


def _read(path: Path, source_format: str) -> SourceProject:
    readers = {"reaper": reaper.read, "dawproject": dawproject.read, "ableton": ableton.read}
    try:
        return readers[source_format](path)
    except ProjectImportError:
        raise
    except (ValueError, KeyError, IndexError, OverflowError, RecursionError) as exc:
        # Damaged or hand-written files can break assumptions anywhere.
        raise ProjectImportError("The project file could not be understood") from exc


def _stems_project(stage: _Stage, infos: dict[str, AudioInfo]) -> SourceProject:
    """Plain audio files as a project: one track for each file."""
    project = SourceProject(format="audio", application="Audio files")
    times = {path: broadcast.start_seconds(stage.file(path)) for path in infos}
    known = [value for value in times.values() if value is not None]
    # Time stamps align stems only when every file has one and they are close together.
    use_times = len(infos) > 1 and len(known) == len(infos) and 0 < max(known) - min(known) <= 3600
    for path, info in infos.items():
        stamp = times[path]
        start = stamp - min(known) if use_times and stamp is not None else 0.0
        project.tracks.append(
            SourceTrack(
                key=path,
                name=PurePosixPath(path).stem.strip()[:200] or "Track",
                clips=[Clip(asset=path, start=start, length=info.duration_seconds)],
            )
        )
    if use_times:
        project.findings.append(
            Finding(level="kept", area="timing", message="Stems were aligned by their time stamps.")
        )
    return project


def _common_name(paths: list[str]) -> str:
    if len(paths) == 1:
        return PurePosixPath(paths[0]).stem
    parents = {PurePosixPath(path).parts[0] for path in paths if len(PurePosixPath(path).parts) > 1}
    return parents.pop() if len(parents) == 1 else "Imported stems"


def _session_rate(project: SourceProject, infos: list[AudioInfo]) -> int:
    if project.sample_rate in _RATES:
        return project.sample_rate
    common = Counter(info.sample_rate for info in infos if info.sample_rate in _RATES)
    return common.most_common(1)[0][0] if common else 48_000


def _inspect(stage: _Stage, relink: dict[str, str]) -> ImportInspection:
    loaded = _load(stage, relink)
    missing: dict[str, MissingAsset] = {}
    listed: list[ImportTrack] = []
    for track in loaded.plan.tracks:
        for reference in track.missing:
            entry = missing.setdefault(
                reference,
                MissingAsset(
                    reference=reference, tracks=[], candidates=loaded.unclear.get(reference, [])
                ),
            )
            entry.tracks.append(track.name)
        listed.append(
            ImportTrack(
                name=track.name,
                group=track.group,
                status="missing" if not track.clips else "partial" if track.missing else "ready",
                start_offset_seconds=track.start,
                duration_seconds=track.end - track.start,
                gain_db=round(track.gain_db, 2),
                pan=track.pan,
                mute=track.mute,
                solo=track.solo,
                clips=track.clip_count,
                rendered=bool(track.clips) and not track.direct,
                plugins=track.plugins,
            )
        )
    return ImportInspection(
        id=stage.id,
        kind=loaded.kind,
        format=loaded.project.format,
        application=loaded.project.application,
        version=loaded.project.version,
        suggested_name=loaded.name,
        tempo=loaded.project.tempo,
        time_signature=loaded.project.time_signature,
        sample_rate=loaded.sample_rate,
        duration_seconds=max((track.end for track in loaded.plan.tracks), default=0.0),
        tracks=listed,
        missing=list(missing.values()),
        files=loaded.files,
        findings=loaded.plan.findings,
        ready=any(track.clips for track in loaded.plan.tracks),
    )


# Confirming


def commit(
    db: Session, import_id: str, *, name: str, relink: dict[str, str], allow_missing: bool
) -> ImportResult:
    """Create a project from a staged import. All of it is saved, or nothing is."""
    stage = _open(import_id)
    loaded = _load(stage, relink)
    ready = [track for track in loaded.plan.tracks if track.clips]
    missing = sorted({ref for track in loaded.plan.tracks for ref in track.missing})
    if not ready:
        raise ProjectImportError(
            "No track has audio. Add the missing files, or import stems instead."
        )
    if missing and not allow_missing:
        raise MissingAudioError(f"{len(missing)} audio files are missing")
    if any(track.start > MAX_OFFSET_SECONDS for track in ready):
        raise ProjectImportError("A track starts more than an hour into the project")

    report = ImportReport(
        kind=loaded.kind,
        format=loaded.project.format,
        application=loaded.project.application,
        version=loaded.project.version,
        source_name=loaded.name,
        tempo=loaded.project.tempo,
        time_signature=loaded.project.time_signature,
        findings=loaded.plan.findings,
        plugins={track.name: track.plugins for track in ready if track.plugins},
        master_plugins=loaded.project.master_plugins,
        missing=missing,
    )
    project = projects.create_project(
        db,
        name=name,
        description=None,
        settings=ProjectSettings.model_validate({"sample_rate": loaded.sample_rate}),
    )
    try:
        session = project.sessions[0]
        warnings = _import(db, stage, loaded, ready, project, session, report)
        result = ImportResult(
            project_id=project.id,
            session_id=session.id,
            track_count=len(session.tracks),
            report=report,
            warnings=warnings,
        )
    except BaseException:
        # Nobody has seen this project yet, so it can go without a trace.
        db.rollback()
        db.delete(project)
        db.commit()
        workspace.remove_workspace(project)
        raise
    shutil.rmtree(stage.folder, ignore_errors=True)
    return result


def _import(
    db: Session,
    stage: _Stage,
    loaded: _Loaded,
    ready: Sequence[plan.PlannedTrack],
    project: Project,
    session: AudioSession,
    report: ImportReport,
) -> list[str]:
    # Several tracks often share files. Two are kept, because audio is large.
    @lru_cache(maxsize=2)
    def decode(reference: str) -> tuple[AudioBuffer, int]:
        return io.load(stage.file(loaded.found[reference]))

    with contextlib.ExitStack() as opened:
        uploads: list[tracks.Upload] = []
        for index, track in enumerate(ready):
            if track.direct:
                original = loaded.found[track.clips[0].asset]
                path, filename = stage.file(original), PurePosixPath(original).name
                start = track.clips[0].start
            else:
                audio, start = stems.render(track.clips, decode, loaded.sample_rate)
                path = stage.folder / f"stem-{index:04d}.wav"
                # Float keeps levels above full scale, as in the source program.
                io.write(path, audio, loaded.sample_rate, bit_depth=32)
                filename = f"{tracks.safe_filename(track.name + '.wav')}"
            info = io.probe(path)
            level = 0.0
            if loaded.kind == "project":
                level = plan.channel_gain_db(track.pan, info.channels, loaded.project.pan_law)
            uploads.append(
                tracks.Upload(
                    filename=filename,
                    stream=opened.enter_context(path.open("rb")),
                    start_offset_seconds=start,
                    name=track.name,
                    gain_db=clamp(track.gain_db + level, MIN_DB, MAX_DB),
                    pan=track.pan,
                    mute=track.mute,
                    solo=track.solo,
                    effects=track.effects,
                )
            )
        decode.cache_clear()
        session.master_gain_db = loaded.project.master_gain_db
        session.master_effects = [e.model_dump() for e in loaded.project.master_effects]
        session.tempo_bpm = loaded.project.tempo
        session.import_report = report.model_dump(mode="json")
        source = loaded.project.application
        summary = (
            f"Imported from {source}"
            if loaded.kind == "project"
            else f"Imported {len(uploads)} files"
        )
        with history.source(kind="import", summary=summary):
            _, warnings = tracks.import_tracks(db, project, session, uploads)
    _keep_source(stage, loaded, project, report)
    return warnings if loaded.kind != "project" else []


def _keep_source(stage: _Stage, loaded: _Loaded, project: Project, report: ImportReport) -> None:
    """Keep the project file and the report next to the session, so nothing is forgotten."""
    folder = workspace.workspace_path(project) / "session" / "import"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "report.json").write_text(report.model_dump_json(indent=2), encoding="utf-8")
    if loaded.document is not None:
        source = stage.file(loaded.document)
        shutil.copyfile(source, folder / f"source{source.suffix}")


def report_of(session: AudioSession) -> ImportReport | None:
    data: dict[str, Any] | None = session.import_report
    return ImportReport.model_validate(data) if data else None
