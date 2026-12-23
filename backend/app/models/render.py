import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import JSON, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.types import UTCDateTime, utcnow

if TYPE_CHECKING:
    from app.models.audio_session import AudioSession


def new_render_id() -> str:
    return str(uuid.uuid4())


class Render(Base):
    """An offline mixdown of a session, written to previews/ or exports/.

    ``mix`` keeps a snapshot of every setting used (tracks, offsets, chains, master), so
    a render can be explained, and reproduced, after the session has changed.
    """

    __tablename__ = "renders"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_render_id)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("audio_sessions.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(16))  # preview | export
    status: Mapped[str] = mapped_column(String(16))  # queued | running | done | failed
    format: Mapped[str] = mapped_column(String(8))
    sample_rate: Mapped[int] = mapped_column(Integer)
    bit_depth: Mapped[int] = mapped_column(Integer)
    channels: Mapped[int] = mapped_column(Integer)
    start_seconds: Mapped[float]
    duration_seconds: Mapped[float | None]
    tail_seconds: Mapped[float]
    # File name inside previews/ or exports/, set once the render has finished.
    file_name: Mapped[str | None] = mapped_column(String(255))
    error: Mapped[str | None] = mapped_column(Text)
    # Process that runs the render. The API and the MCP server are separate processes, so
    # a render is only marked interrupted when the process that owns it has gone.
    worker_pid: Mapped[int | None] = mapped_column(Integer)
    # Session revision the render was taken from.
    session_revision: Mapped[int | None] = mapped_column(Integer)
    # The history entry whose settings were rendered (see app.services.history).
    revision_id: Mapped[str | None] = mapped_column(
        ForeignKey("session_revisions.id", ondelete="SET NULL"), index=True
    )
    mix: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    # app.audio.analysis.AnalysisReport of the rendered file.
    analysis: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, server_default=func.now()
    )
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    session: Mapped["AudioSession"] = relationship(back_populates="renders")
