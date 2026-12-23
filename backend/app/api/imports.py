"""Importing a stereo mix, stems, or a DAW project as a new Mixsmith project."""

from typing import Annotated, Any

from fastapi import APIRouter, File, Form, HTTPException, UploadFile, status

from app.api.projects import get_project
from app.api.tracks import get_session
from app.core.deps import SessionDep
from app.importers.model import ProjectImportError
from app.schemas.imports import (
    ImportCommit,
    ImportInspection,
    ImportRelink,
    ImportReport,
    ImportResult,
)
from app.services import imports
from app.services.tracks import ImportRejectedError

router = APIRouter(tags=["imports"])

RESPONSES: dict[int | str, dict[str, Any]] = {
    404: {"description": "The import does not exist or it expired"},
    422: {"description": "The files cannot be imported"},
}
Files = Annotated[list[UploadFile], File(description="Audio, a ZIP, or a project with its audio")]
Paths = Annotated[
    list[str] | None, Form(description="Path of each file inside the chosen folder, in order")
]


def _incoming(files: list[UploadFile], paths: list[str] | None) -> list[imports.Incoming]:
    if paths and len(paths) != len(files):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Send one path for each file, or none"
        )
    names = paths or [file.filename or "" for file in files]
    return [
        imports.Incoming(path=name, stream=file.file)
        for name, file in zip(names, files, strict=True)
    ]


def _error(exc: Exception) -> HTTPException:
    if isinstance(exc, imports.ImportNotFoundError):
        return HTTPException(status.HTTP_404_NOT_FOUND, "This import expired. Start again.")
    if isinstance(exc, imports.MissingAudioError):
        return HTTPException(status.HTTP_409_CONFLICT, str(exc))
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc))


HANDLED = (
    ProjectImportError,
    ImportRejectedError,
    imports.ImportNotFoundError,
    imports.MissingAudioError,
)


@router.post(
    "/imports",
    response_model=ImportInspection,
    status_code=status.HTTP_201_CREATED,
    summary="Inspect files before importing them",
    description=(
        "Send a stereo mix, stems, a ZIP of either, or a REAPER (.rpp), DAWproject "
        "(.dawproject), or Ableton Live (.als) project with its audio. Nothing is imported "
        "until the import is confirmed."
    ),
    responses={422: RESPONSES[422]},
)
def create_import(files: Files, paths: Paths = None) -> ImportInspection:
    try:
        return imports.create(_incoming(files, paths))
    except HANDLED as exc:
        raise _error(exc) from exc


@router.post(
    "/imports/{import_id}/files",
    response_model=ImportInspection,
    summary="Add audio that was missing",
    responses=RESPONSES,
)
def add_import_files(import_id: str, files: Files, paths: Paths = None) -> ImportInspection:
    try:
        return imports.add_files(import_id, _incoming(files, paths), {})
    except HANDLED as exc:
        raise _error(exc) from exc


@router.post(
    "/imports/{import_id}/relink",
    response_model=ImportInspection,
    summary="Inspect again with files chosen for unclear references",
    responses=RESPONSES,
)
def relink_import(import_id: str, payload: ImportRelink) -> ImportInspection:
    try:
        return imports.inspect(import_id, payload.relink)
    except HANDLED as exc:
        raise _error(exc) from exc


@router.post(
    "/imports/{import_id}/commit",
    response_model=ImportResult,
    status_code=status.HTTP_201_CREATED,
    summary="Create a project from an inspected import",
    responses={**RESPONSES, 409: {"description": "Audio is missing"}},
)
def commit_import(import_id: str, payload: ImportCommit, db: SessionDep) -> ImportResult:
    try:
        return imports.commit(
            db,
            import_id,
            name=payload.name,
            relink=payload.relink,
            allow_missing=payload.allow_missing,
        )
    except HANDLED as exc:
        raise _error(exc) from exc


@router.delete(
    "/imports/{import_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Forget an import",
    responses={404: RESPONSES[404]},
)
def discard_import(import_id: str) -> None:
    try:
        imports.discard(import_id)
    except imports.ImportNotFoundError as exc:
        raise _error(exc) from exc


@router.get(
    "/projects/{project_id}/sessions/{session_id}/import-report",
    response_model=ImportReport | None,
    summary="What was carried over when the session was imported",
    responses={404: {"description": "Project or session not found"}},
)
def read_import_report(project_id: str, session_id: int, db: SessionDep) -> ImportReport | None:
    return imports.report_of(get_session(db, get_project(db, project_id), session_id))
