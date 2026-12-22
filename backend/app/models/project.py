import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.types import UTCDateTime, utcnow
from app.models.audio_session import AudioSession


def new_id() -> str:
    return str(uuid.uuid4())


class Project(Base):
    """A song or record being mixed. Its files live in a workspace folder on disk."""

    __tablename__ = "projects"

    # UUIDs keep workspace folder names stable when a project is renamed.
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    # Project-level settings, validated by app.schemas.project.ProjectSettings.
    settings: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    # Folder name under DATA_DIR/projects. Relative, so the data folder can be moved.
    workspace_dir: Mapped[str] = mapped_column(String(255), unique=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, server_default=func.now(), onupdate=utcnow
    )

    sessions: Mapped[list[AudioSession]] = relationship(
        back_populates="project",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="AudioSession.created_at",
    )
