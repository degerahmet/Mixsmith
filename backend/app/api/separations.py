"""Vocal separation: split a track into new vocal and instrumental tracks."""

from typing import Any

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.projects import get_project
from app.api.tracks import get_session, get_track
from app.audio import separation
from app.audio.types import AudioError
from app.core.deps import SessionDep
from app.models import AudioSession, Project, Separation
from app.schemas.separation import SeparationRead, SeparationSupport
from app.services import separations

router = APIRouter(tags=["separation"])

NOT_FOUND: dict[int | str, dict[str, Any]] = {
    404: {"description": "Project, session, track, or separation not found"}
}


def get_separation(db: Session, project: Project, separation_id: str) -> Separation:
    job = db.scalar(
        select(Separation)
        .join(AudioSession)
        .where(Separation.id == separation_id, AudioSession.project_id == project.id)
    )
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Separation not found")
    return separations.refresh_status(db, job)


@router.get(
    "/audio/separation",
    response_model=SeparationSupport,
    summary="Whether vocal separation is installed",
)
def support() -> SeparationSupport:
    model = separation.model_info()
    problem = separation.problem()
    return SeparationSupport(
        available=problem is None,
        problem=problem,
        setup_command=separation.setup_command(),
        downloading=problem is not None and separation.downloading(),
        model=model.name,
        model_license=model.license,
        model_source=model.source,
        download_bytes=sum(file.size for file in model.files),
        max_seconds=separation.MAX_SECONDS,
    )


@router.post(
    "/projects/{project_id}/tracks/{track_id}/separations",
    response_model=SeparationRead,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Separate a track's vocals",
    description=(
        "Runs in the background. When it is done, the session has two new tracks, vocals and "
        "instrumental, and the source track is muted. The original file is never changed."
    ),
    responses={
        **NOT_FOUND,
        409: {"description": "Separation is not installed, or already runs for this track"},
        422: {"description": "The track is too long, or the disk is full"},
    },
)
def create_separation(project_id: str, track_id: int, db: SessionDep) -> SeparationRead:
    project = get_project(db, project_id)
    track = get_track(db, project, track_id)
    try:
        job = separations.create(db, project, track)
    except (separation.SeparationUnavailableError, separations.SeparationBusyError) as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except AudioError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    return SeparationRead.model_validate(job)


@router.get(
    "/projects/{project_id}/sessions/{session_id}/separations",
    response_model=list[SeparationRead],
    summary="List a session's separations, newest first",
    responses=NOT_FOUND,
)
def list_separations(project_id: str, session_id: int, db: SessionDep) -> list[SeparationRead]:
    session = get_session(db, get_project(db, project_id), session_id)
    return [SeparationRead.model_validate(job) for job in separations.listing(db, session)]


@router.get(
    "/projects/{project_id}/separations/{separation_id}",
    response_model=SeparationRead,
    summary="Get a separation",
    responses=NOT_FOUND,
)
def read_separation(project_id: str, separation_id: str, db: SessionDep) -> SeparationRead:
    return SeparationRead.model_validate(
        get_separation(db, get_project(db, project_id), separation_id)
    )


@router.post(
    "/projects/{project_id}/separations/{separation_id}/cancel",
    response_model=SeparationRead,
    summary="Stop a separation",
    responses={**NOT_FOUND, 409: {"description": "It has finished or is saving its tracks"}},
)
def cancel_separation(project_id: str, separation_id: str, db: SessionDep) -> SeparationRead:
    job = get_separation(db, get_project(db, project_id), separation_id)
    if not separations.cancel(db, job):
        raise HTTPException(
            status.HTTP_409_CONFLICT, "The separation has finished, or is adding its tracks"
        )
    db.refresh(job)
    return SeparationRead.model_validate(job)
