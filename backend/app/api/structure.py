"""Tempo, key, and sections of a session."""

from fastapi import APIRouter

from app.api.projects import get_project
from app.api.tracks import NOT_FOUND, audio_error, get_session
from app.audio.types import AudioError
from app.core.deps import SessionDep
from app.models import AudioSession, Project
from app.schemas.audio import SectionsUpdate, StructureRead
from app.services import structure

router = APIRouter(prefix="/projects/{project_id}/sessions/{session_id}", tags=["tracks"])


def to_read(project: Project, session: AudioSession) -> StructureRead:
    estimate = structure.cached(project, session)
    return StructureRead(
        estimate=estimate,
        sections=structure.sections(session, estimate),
        edited=bool(session.sections),
    )


@router.get(
    "/structure",
    response_model=StructureRead,
    summary="Get the estimated tempo, key, and sections, if they were estimated before",
    responses=NOT_FOUND,
)
def read_structure(project_id: str, session_id: int, db: SessionDep) -> StructureRead:
    project = get_project(db, project_id)
    return to_read(project, get_session(db, project, session_id))


@router.post(
    "/structure",
    response_model=StructureRead,
    summary="Estimate tempo, key, and sections from the original files",
    responses=NOT_FOUND,
)
def analyze_structure(project_id: str, session_id: int, db: SessionDep) -> StructureRead:
    project = get_project(db, project_id)
    session = get_session(db, project, session_id)
    try:
        structure.analyze(project, session)
    except AudioError as exc:
        raise audio_error(exc) from exc
    return to_read(project, session)


@router.put(
    "/sections",
    response_model=StructureRead,
    summary="Name or move the sections; an empty list goes back to the estimated ones",
    responses=NOT_FOUND,
)
def update_sections(
    project_id: str, session_id: int, payload: SectionsUpdate, db: SessionDep
) -> StructureRead:
    project = get_project(db, project_id)
    session = get_session(db, project, session_id)
    structure.save_sections(db, session, payload.sections)
    return to_read(project, session)
