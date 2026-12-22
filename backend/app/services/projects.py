"""Project operations shared by the API, the seed script, and (later) the MCP server."""

from sqlalchemy.orm import Session

from app.models import AudioSession, Project
from app.models.project import new_id
from app.schemas.project import ProjectSettings
from app.services import workspace

DEFAULT_SESSION_NAME = "Main mix"


def create_project(
    db: Session, *, name: str, description: str | None, settings: ProjectSettings
) -> Project:
    """Save a project with a default session and create its workspace folders."""
    project = Project(
        id=new_id(), name=name, description=description, settings=settings.model_dump()
    )
    project.workspace_dir = project.id
    project.sessions.append(
        AudioSession(
            name=DEFAULT_SESSION_NAME,
            sample_rate=settings.sample_rate,
            bit_depth=settings.bit_depth,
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
    return project
