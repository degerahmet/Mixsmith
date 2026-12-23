"""Project workspaces: one folder per project on the local disk.

Layout under DATA_DIR/projects/<project id>/:

    originals/    imported audio and stems, never modified
    references/   commercial tracks to compare the mix against
    previews/     short renders for listening in the studio, and waveform caches
    exports/      final mixes and masters
    session/      project.json and other session metadata

SQLite is the source of truth; session/project.json is a readable mirror so a
workspace folder still makes sense on its own, for example in a backup.
"""

import json
import shutil
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.core.config import APP_VERSION, settings
from app.models import Project
from app.schemas.project import ProjectSettings, WorkspaceFolder, WorkspaceFolderName

FOLDERS: dict[WorkspaceFolderName, str] = {
    "originals": "Imported audio files and stems, kept untouched",
    "references": "Reference tracks to compare the mix against",
    "previews": "Short renders for listening in the studio",
    "exports": "Final mixes and masters",
    "session": "Session metadata (project.json)",
}

METADATA_FILE = "project.json"


class WorkspaceError(Exception):
    """A workspace folder could not be used."""


def projects_root() -> Path:
    return settings.projects_dir


def trash_root() -> Path:
    return settings.data_dir / "trash"


def workspace_path(project: Project) -> Path:
    root = projects_root().resolve()
    path = (root / project.workspace_dir).resolve()
    # workspace_dir is written by us, but never let a bad value escape the projects folder.
    if path.parent != root:
        raise WorkspaceError(f"Workspace folder {project.workspace_dir!r} is outside {root}")
    return path


def folders(project: Project) -> list[WorkspaceFolder]:
    base = workspace_path(project)
    return [
        WorkspaceFolder(name=name, path=str(base / name), description=description)
        for name, description in FOLDERS.items()
    ]


def create_workspace(project: Project) -> Path:
    """Create the workspace folders. Safe to call again on an existing workspace."""
    base = workspace_path(project)
    for name in FOLDERS:
        (base / name).mkdir(parents=True, exist_ok=True)
    write_metadata(project)
    return base


def write_metadata(project: Project) -> None:
    data: dict[str, Any] = {
        "format": "mixsmith.project",
        "format_version": 1,
        "app_version": APP_VERSION,
        "id": project.id,
        "name": project.name,
        "description": project.description,
        "settings": ProjectSettings.model_validate(project.settings or {}).model_dump(),
        "sessions": [
            {
                "id": session.id,
                "name": session.name,
                "sample_rate": session.sample_rate,
                "bit_depth": session.bit_depth,
                "tempo_bpm": session.tempo_bpm,
                "buses": session.buses or [],
                "sections": session.sections or [],
                "master": {"gain_db": session.master_gain_db, "effects": session.master_effects},
                "tracks": [
                    {
                        "id": track.id,
                        "name": track.name,
                        "file": f"originals/{track.stored_filename}",
                        "source_filename": track.source_filename,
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
            }
            for session in project.sessions
        ],
        "written_at": datetime.now(UTC).isoformat(),
    }
    target = workspace_path(project) / "session" / METADATA_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    # Write then rename, so a crash never leaves a half-written file behind.
    tmp = target.with_suffix(f".{uuid.uuid4().hex[:8]}.tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    tmp.replace(target)


def trash_workspace(project: Project) -> Path | None:
    """Move a workspace to DATA_DIR/trash instead of deleting audio outright.

    Returns where it went, or None if there was no folder to move.
    """
    source = workspace_path(project)
    if not source.exists():
        return None
    trash = trash_root()
    trash.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    target = trash / f"{project.workspace_dir}-{stamp}"
    shutil.move(source, target)
    return target


def remove_workspace(project: Project) -> None:
    """Delete a workspace for good. Only used to undo a project that failed to save."""
    shutil.rmtree(workspace_path(project), ignore_errors=True)
