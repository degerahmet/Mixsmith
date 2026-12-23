"""Version history of a session: list, name, accept or reject, restore, preview, compare."""

from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.projects import get_project
from app.api.renders import to_read as render_to_read
from app.api.tracks import get_session
from app.core.deps import SessionDep
from app.models import AudioSession, Project, SessionRevision
from app.schemas.audio import RenderRead
from app.schemas.revision import (
    CleanupResult,
    RestoreRequest,
    RestoreResult,
    RevisionComparison,
    RevisionDetail,
    RevisionPage,
    RevisionRead,
    RevisionUpdate,
)
from app.services import versions
from app.services.sessions import RevisionConflictError

router = APIRouter(prefix="/projects/{project_id}/sessions/{session_id}", tags=["versions"])

NOT_FOUND: dict[int | str, dict[str, Any]] = {
    404: {"description": "Project, session, or version not found"}
}


def _open(db: Session, project_id: str, session_id: int) -> tuple[Project, AudioSession]:
    project = get_project(db, project_id)
    return project, get_session(db, project, session_id)


def _revision(db: Session, session: AudioSession, revision_id: str) -> SessionRevision:
    revision = db.scalar(
        select(SessionRevision).where(
            SessionRevision.id == revision_id, SessionRevision.session_id == session.id
        )
    )
    if revision is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Version not found")
    return revision


@router.get(
    "/revisions",
    response_model=RevisionPage,
    summary="Version history, newest first",
    responses=NOT_FOUND,
)
def list_revisions(
    project_id: str,
    session_id: int,
    db: SessionDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> RevisionPage:
    project, session = _open(db, project_id, session_id)
    data = versions.load(db, project, session)
    return RevisionPage(
        items=versions.describe_all(data, limit, offset),
        total=len(data.rows),
        session_revision=session.revision,
    )


# Declared before /{revision_id}, which would otherwise match "compare".
@router.get(
    "/revisions/compare",
    response_model=RevisionComparison,
    summary="Compare two versions: settings, measurements, and loudness match",
    responses=NOT_FOUND,
)
def compare_revisions(
    project_id: str, session_id: int, a: str, b: str, db: SessionDep
) -> RevisionComparison:
    project, session = _open(db, project_id, session_id)
    data = versions.load(db, project, session)
    return versions.compare(data, _revision(db, session, a), _revision(db, session, b))


@router.get(
    "/revisions/{revision_id}",
    response_model=RevisionDetail,
    summary="Read one version",
    responses=NOT_FOUND,
)
def read_revision(
    project_id: str, session_id: int, revision_id: str, db: SessionDep
) -> RevisionDetail:
    project, session = _open(db, project_id, session_id)
    data = versions.load(db, project, session)
    return versions.detail(data, _revision(db, session, revision_id))


@router.patch(
    "/revisions/{revision_id}",
    response_model=RevisionRead,
    summary="Name a version, or accept or reject it",
    responses=NOT_FOUND,
)
def update_revision(
    project_id: str, session_id: int, revision_id: str, payload: RevisionUpdate, db: SessionDep
) -> RevisionRead:
    project, session = _open(db, project_id, session_id)
    revision = _revision(db, session, revision_id)
    versions.annotate(db, revision, payload.model_dump(exclude_unset=True))
    return versions.describe(versions.load(db, project, session), revision)


@router.post(
    "/revisions/{revision_id}/restore",
    response_model=RestoreResult,
    summary="Restore a version as a new version",
    description="Nothing is discarded: later versions stay in the history.",
    responses={
        **NOT_FOUND,
        409: {"description": "The session changed, already matches, or an original is missing"},
    },
)
def restore_revision(
    project_id: str, session_id: int, revision_id: str, payload: RestoreRequest, db: SessionDep
) -> RestoreResult:
    project, session = _open(db, project_id, session_id)
    revision = _revision(db, session, revision_id)
    try:
        created, missing = versions.restore(
            db,
            project,
            session,
            revision,
            expected_revision=payload.expected_revision,
            request_id=payload.request_id,
            skip_missing=payload.skip_missing,
        )
    except (
        RevisionConflictError,
        versions.VersionConflictError,
        versions.MissingOriginalsError,
    ) as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    session = get_session(db, project, session_id)
    return RestoreResult(
        revision=versions.describe(versions.load(db, project, session), created),
        session_revision=session.revision,
        missing_tracks=missing,
    )


@router.post(
    "/revisions/{revision_id}/preview",
    response_model=RenderRead,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Render (or regenerate) a version's preview",
    responses=NOT_FOUND,
)
def preview_revision(
    project_id: str, session_id: int, revision_id: str, db: SessionDep
) -> RenderRead:
    project, session = _open(db, project_id, session_id)
    revision = _revision(db, session, revision_id)
    data = versions.load(db, project, session)
    return render_to_read(project, versions.render_preview(db, project, session, data, revision))


@router.post(
    "/previews/cleanup",
    response_model=CleanupResult,
    summary="Delete previews that nothing uses (dry run by default)",
    responses=NOT_FOUND,
)
def cleanup_previews(
    project_id: str,
    session_id: int,
    db: SessionDep,
    dry_run: Annotated[bool, Query()] = True,
) -> CleanupResult:
    project, session = _open(db, project_id, session_id)
    return versions.cleanup_previews(db, project, session, dry_run=dry_run)
