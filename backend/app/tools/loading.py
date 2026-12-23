"""Shared by the tool modules: loading rows inside a client's scope, and error mapping."""

from collections.abc import Iterator
from contextlib import contextmanager

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.audio.types import AudioError
from app.models import AudioSession, Project, Render, Track
from app.services import buses, chains, references, renders, sessions, workspace
from app.tools.registry import (
    AudioToolError,
    ConflictError,
    ForbiddenError,
    InvalidArgumentsError,
    NotFoundError,
    ToolContext,
    describe_errors,
)


@contextmanager
def service_errors() -> Iterator[None]:
    """Turn service exceptions into structured tool failures."""
    try:
        yield
    except sessions.RevisionConflictError as exc:
        raise ConflictError(
            str(exc),
            session_id=exc.session_id,
            expected_revision=exc.expected,
            current_revision=exc.current,
        ) from exc
    except buses.BusNotFoundError as exc:
        raise NotFoundError(str(exc)) from exc
    except (chains.ChainEditError, buses.RoutingError) as exc:
        raise InvalidArgumentsError(str(exc)) from exc
    except references.ReferenceError as exc:
        raise NotFoundError(str(exc)) from exc
    except workspace.WorkspaceError as exc:
        raise ForbiddenError(str(exc)) from exc
    except AudioError as exc:
        raise AudioToolError(str(exc)) from exc
    except ValidationError as exc:
        raise InvalidArgumentsError(describe_errors(exc)) from exc


# Loading rows, always inside the scope


def load_project(ctx: ToolContext, db: Session, project_id: str) -> Project:
    if not ctx.scope.allows(project_id):
        raise ForbiddenError(f"Project {project_id} is not in this server's authorized projects")
    project = db.scalar(
        select(Project).where(Project.id == project_id).options(selectinload(Project.sessions))
    )
    if project is None:
        raise NotFoundError("Project not found")
    return project


def load_session(db: Session, project: Project, session_id: int) -> AudioSession:
    session = db.scalar(
        select(AudioSession)
        .where(AudioSession.id == session_id, AudioSession.project_id == project.id)
        .options(selectinload(AudioSession.tracks))
    )
    if session is None:
        raise NotFoundError("Session not found")
    return session


def load_track(db: Session, project: Project, track_id: int) -> Track:
    track = db.scalar(
        select(Track)
        .join(AudioSession)
        .where(Track.id == track_id, AudioSession.project_id == project.id)
    )
    if track is None:
        raise NotFoundError("Track not found")
    return track


def load_render(db: Session, project: Project, render_id: str) -> Render:
    render = db.scalar(
        select(Render)
        .join(AudioSession)
        .where(Render.id == render_id, AudioSession.project_id == project.id)
    )
    if render is None:
        raise NotFoundError("Render not found")
    return renders.refresh_status(db, render)
