"""Reference tracks: commercial or earlier mixes in a project's references/ folder.

Files are named by the user (copied into the folder by hand, or later by an import
endpoint). Callers pass a bare file name; every lookup is resolved inside references/,
so names with folders, "..", hidden files, or symlinks that point elsewhere are refused.
Analysis reports are cached in previews/reference-analysis/, keyed by size and mtime.
"""

import hashlib
import json
from pathlib import Path

from pydantic import BaseModel

from app.audio import analysis, io
from app.audio.types import AudioError
from app.models import Project
from app.services import workspace

CACHE_DIR = "reference-analysis"


class ReferenceError(LookupError):
    """The reference file name is not allowed, or there is no such file."""


class ReferenceFile(BaseModel):
    file_name: str
    format: io.AudioFormat
    file_size: int


def references_dir(project: Project) -> Path:
    return workspace.workspace_path(project) / "references"


def list_references(project: Project) -> list[ReferenceFile]:
    folder = references_dir(project)
    if not folder.is_dir():
        return []
    found = []
    for path in sorted(folder.iterdir()):
        if path.name.startswith(".") or not path.is_file():
            continue
        try:
            reference_path(project, path.name)
            audio_format = io.format_for(path)
        except (ReferenceError, AudioError):
            continue
        found.append(
            ReferenceFile(file_name=path.name, format=audio_format, file_size=path.stat().st_size)
        )
    return found


def reference_path(project: Project, file_name: str) -> Path:
    """The file ``file_name`` in references/, refusing anything that would leave it."""
    if (
        not file_name
        or file_name != Path(file_name).name
        or "\\" in file_name
        or "\x00" in file_name
        or file_name.startswith(".")
    ):
        raise ReferenceError("Give the bare name of a file in the project's references/ folder")
    folder = references_dir(project).resolve()
    path = (folder / file_name).resolve()
    if path.parent != folder:
        raise ReferenceError("Give the bare name of a file in the project's references/ folder")
    if not path.is_file():
        raise ReferenceError(f"There is no reference file named {file_name!r}")
    try:
        io.format_for(path)
    except AudioError as exc:
        raise ReferenceError(str(exc)) from exc
    return path


def analyze_reference(project: Project, file_name: str) -> analysis.AnalysisReport:
    path = reference_path(project, file_name)
    stat = path.stat()
    key = hashlib.sha256(f"{path.name}:{stat.st_size}:{stat.st_mtime_ns}".encode()).hexdigest()
    cache = workspace.workspace_path(project) / "previews" / CACHE_DIR / f"{key[:32]}.json"
    try:
        return analysis.AnalysisReport.model_validate(json.loads(cache.read_text("utf-8")))
    except (OSError, ValueError):
        pass
    audio, rate = io.load(path)
    report = analysis.analyze(audio, rate)
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(report.model_dump_json(), encoding="utf-8")
    return report
