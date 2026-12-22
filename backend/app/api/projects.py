"""Projects, their settings, and their audio sessions.

Mixsmith runs on your own machine, so these endpoints need no login.
"""

import logging
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.deps import SessionDep
from app.models import AudioSession, Project
from app.models.project import new_id
from app.schemas.project import (
    AudioSessionCreate,
    AudioSessionRead,
    ProjectCreate,
    ProjectDetail,
    ProjectPage,
    ProjectRead,
    ProjectSettings,
    ProjectSettingsUpdate,
    ProjectUpdate,
)
from app.services import workspace

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/projects", tags=["projects"])

NOT_FOUND: dict[int | str, dict[str, Any]] = {404: {"description": "Project not found"}}
DEFAULT_SESSION_NAME = "Main mix"


def get_project(db: Session, project_id: str) -> Project:
    project = db.scalar(
        select(Project).where(Project.id == project_id).options(selectinload(Project.sessions))
    )
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
    return project


def to_read(project: Project) -> ProjectRead:
    return ProjectRead(
        id=project.id,
        name=project.name,
        description=project.description,
        settings=ProjectSettings.model_validate(project.settings or {}),
        workspace_path=str(workspace.workspace_path(project)),
        session_count=len(project.sessions),
        created_at=project.created_at,
        updated_at=project.updated_at,
    )


def to_detail(project: Project) -> ProjectDetail:
    return ProjectDetail(
        **to_read(project).model_dump(),
        sessions=[AudioSessionRead.model_validate(s) for s in project.sessions],
        folders=workspace.folders(project),
    )


def save_and_sync(db: Session, project: Project) -> Project:
    """Commit, reload, and refresh the workspace's project.json mirror."""
    db.commit()
    project = get_project(db, project.id)
    workspace.write_metadata(project)
    return project


@router.get("", response_model=ProjectPage, summary="List projects, most recently changed first")
def list_projects(
    db: SessionDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ProjectPage:
    total = db.scalar(select(func.count()).select_from(Project)) or 0
    rows = db.scalars(
        select(Project)
        .options(selectinload(Project.sessions))
        .order_by(Project.updated_at.desc(), Project.created_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return ProjectPage(items=[to_read(row) for row in rows], total=total, limit=limit, offset=offset)


@router.post(
    "",
    response_model=ProjectDetail,
    status_code=status.HTTP_201_CREATED,
    summary="Create a project and its workspace folders",
)
def create_project(payload: ProjectCreate, db: SessionDep) -> ProjectDetail:
    project = Project(
        id=new_id(),
        name=payload.name,
        description=payload.description,
        settings=payload.settings.model_dump(),
    )
    project.workspace_dir = project.id
    project.sessions.append(
        AudioSession(
            name=DEFAULT_SESSION_NAME,
            sample_rate=payload.settings.sample_rate,
            bit_depth=payload.settings.bit_depth,
        )
    )
    db.add(project)
    db.flush()
    workspace.create_workspace(project)
    try:
        db.commit()
    except Exception:
        # Do not leave an orphaned folder behind for a project that was never saved.
        db.rollback()
        workspace.remove_workspace(project)
        raise
    return to_detail(get_project(db, project.id))


@router.get("/{project_id}", response_model=ProjectDetail, summary="Open a project", responses=NOT_FOUND)
def read_project(project_id: str, db: SessionDep) -> ProjectDetail:
    project = get_project(db, project_id)
    # Recreate folders someone deleted by hand, so the studio can always write to them.
    workspace.create_workspace(project)
    return to_detail(project)


@router.patch(
    "/{project_id}",
    response_model=ProjectDetail,
    summary="Rename a project or change its description",
    responses=NOT_FOUND,
)
def update_project(project_id: str, payload: ProjectUpdate, db: SessionDep) -> ProjectDetail:
    project = get_project(db, project_id)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(project, field, value)
    return to_detail(save_and_sync(db, project))


@router.delete(
    "/{project_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a project and move its workspace to the trash folder",
    responses=NOT_FOUND,
)
def delete_project(project_id: str, db: SessionDep) -> None:
    project = get_project(db, project_id)
    db.delete(project)
    db.commit()
    try:
        moved_to = workspace.trash_workspace(project)
    except OSError:
        # The project is gone from the database; a leftover folder is harmless.
        logger.exception("Could not move the workspace of project %s to the trash", project_id)
        return
    if moved_to is not None:
        logger.info("Moved workspace of project %s to %s", project_id, moved_to)


@router.get(
    "/{project_id}/settings",
    response_model=ProjectSettings,
    summary="Get a project's settings",
    responses=NOT_FOUND,
)
def read_settings(project_id: str, db: SessionDep) -> ProjectSettings:
    return ProjectSettings.model_validate(get_project(db, project_id).settings or {})


@router.patch(
    "/{project_id}/settings",
    response_model=ProjectSettings,
    summary="Change some of a project's settings",
    responses=NOT_FOUND,
)
def update_settings(
    project_id: str, payload: ProjectSettingsUpdate, db: SessionDep
) -> ProjectSettings:
    project = get_project(db, project_id)
    current = ProjectSettings.model_validate(project.settings or {})
    changes = payload.model_dump(exclude_unset=True)
    # null is meaningful only for optional settings; for the others it means "no change".
    optional = {"ollama_model"}
    changes = {k: v for k, v in changes.items() if v is not None or k in optional}
    merged = ProjectSettings.model_validate({**current.model_dump(), **changes})
    project.settings = merged.model_dump()
    save_and_sync(db, project)
    return merged


@router.get(
    "/{project_id}/sessions",
    response_model=list[AudioSessionRead],
    summary="List a project's audio sessions",
    responses=NOT_FOUND,
)
def list_sessions(project_id: str, db: SessionDep) -> list[AudioSession]:
    return get_project(db, project_id).sessions


@router.post(
    "/{project_id}/sessions",
    response_model=AudioSessionRead,
    status_code=status.HTTP_201_CREATED,
    summary="Add an audio session to a project",
    responses=NOT_FOUND,
)
def create_session(project_id: str, payload: AudioSessionCreate, db: SessionDep) -> AudioSession:
    project = get_project(db, project_id)
    project_settings = ProjectSettings.model_validate(project.settings or {})
    session = AudioSession(
        name=payload.name,
        notes=payload.notes,
        sample_rate=payload.sample_rate or project_settings.sample_rate,
        bit_depth=payload.bit_depth or project_settings.bit_depth,
        tempo_bpm=payload.tempo_bpm,
    )
    # Append through the relationship so the loaded collection (and project.json) include it.
    project.sessions.append(session)
    save_and_sync(db, project)
    db.refresh(session)
    return session
