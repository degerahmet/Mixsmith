"""Offline renders: queue a mixdown, follow its progress, and download the file."""

from typing import Any, cast

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.projects import get_project
from app.api.tracks import get_session
from app.audio.analysis import AnalysisReport
from app.audio.io import WriteFormat
from app.core.deps import SessionDep
from app.models import AudioSession, Project, Render
from app.schemas.audio import RenderCreate, RenderKind, RenderRead, RenderStatus
from app.services import jobs, renders

router = APIRouter(prefix="/projects/{project_id}", tags=["renders"])

NOT_FOUND: dict[int | str, dict[str, Any]] = {
    404: {"description": "Project, session, or render not found"}
}


def get_render(db: Session, project: Project, render_id: str) -> Render:
    render = db.scalar(
        select(Render)
        .join(AudioSession)
        .where(Render.id == render_id, AudioSession.project_id == project.id)
    )
    if render is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Render not found")
    return renders.refresh_status(db, render)


def to_read(project: Project, render: Render) -> RenderRead:
    path = renders.render_file(project, render)
    return RenderRead(
        id=render.id,
        session_id=render.session_id,
        kind=cast(RenderKind, render.kind),
        status=cast(RenderStatus, render.status),
        format=cast(WriteFormat, render.format),
        sample_rate=render.sample_rate,
        bit_depth=render.bit_depth,
        channels=render.channels,
        start_seconds=render.start_seconds,
        duration_seconds=render.duration_seconds,
        tail_seconds=render.tail_seconds,
        file_name=render.file_name,
        file_path=str(path) if path else None,
        error=render.error,
        analysis=AnalysisReport.model_validate(render.analysis) if render.analysis else None,
        created_at=render.created_at,
        started_at=render.started_at,
        finished_at=render.finished_at,
    )


@router.post(
    "/sessions/{session_id}/renders",
    response_model=RenderRead,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Queue an offline render of a session",
    description=(
        "Renders run in the background. Poll `GET /renders/{render_id}` until `status` "
        "is `done` or `failed`. Previews go to previews/, exports to exports/."
    ),
    responses=NOT_FOUND,
)
def create_render(
    project_id: str, session_id: int, payload: RenderCreate, db: SessionDep
) -> RenderRead:
    project = get_project(db, project_id)
    session = get_session(db, project, session_id)
    return to_read(project, renders.create_render(db, project, session, payload))


@router.get(
    "/sessions/{session_id}/renders",
    response_model=list[RenderRead],
    summary="List a session's renders, newest first",
    responses=NOT_FOUND,
)
def list_renders(project_id: str, session_id: int, db: SessionDep) -> list[RenderRead]:
    project = get_project(db, project_id)
    session = get_session(db, project, session_id)
    return [to_read(project, renders.refresh_status(db, r)) for r in session.renders]


@router.get(
    "/renders/{render_id}", response_model=RenderRead, summary="Get a render", responses=NOT_FOUND
)
def read_render(project_id: str, render_id: str, db: SessionDep) -> RenderRead:
    project = get_project(db, project_id)
    return to_read(project, get_render(db, project, render_id))


@router.get(
    "/renders/{render_id}/file",
    response_class=FileResponse,
    summary="Download a finished render",
    responses={**NOT_FOUND, 409: {"description": "The render has not finished"}},
)
def render_file(project_id: str, render_id: str, db: SessionDep) -> FileResponse:
    project = get_project(db, project_id)
    render = get_render(db, project, render_id)
    path = renders.render_file(project, render)
    if render.status != "done" or path is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "The render has not finished")
    if not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "The rendered file is missing")
    return FileResponse(path, filename=path.name)


@router.delete(
    "/renders/{render_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a render and its file",
    responses={**NOT_FOUND, 409: {"description": "The render is still running"}},
)
def delete_render(project_id: str, render_id: str, db: SessionDep) -> None:
    project = get_project(db, project_id)
    render = get_render(db, project, render_id)
    if jobs.is_active(render.id):
        raise HTTPException(status.HTTP_409_CONFLICT, "The render is still running")
    renders.delete_render(db, project, render)
