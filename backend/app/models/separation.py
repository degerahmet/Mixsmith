import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import UTCDateTime, utcnow


def new_separation_id() -> str:
    return str(uuid.uuid4())


class Separation(Base):
    """A job that splits one track into a vocal and an instrumental track.

    The source track and its file stay; the results are ordinary new tracks.
    """

    __tablename__ = "separations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_separation_id)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("audio_sessions.id", ondelete="CASCADE"), index=True
    )
    # Empty once the track has been removed. The name is kept for messages.
    track_id: Mapped[int | None] = mapped_column(ForeignKey("tracks.id", ondelete="SET NULL"))
    track_name: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(16))  # queued | running | done | failed | cancelled
    # Share of the model's work that is done, 0 to 1. None until the model has loaded.
    progress: Mapped[float | None]
    model: Mapped[str] = mapped_column(String(200))
    error: Mapped[str | None] = mapped_column(Text)
    worker_pid: Mapped[int | None] = mapped_column(Integer)
    vocals_track_id: Mapped[int | None] = mapped_column(
        ForeignKey("tracks.id", ondelete="SET NULL")
    )
    instrumental_track_id: Mapped[int | None] = mapped_column(
        ForeignKey("tracks.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, server_default=func.now()
    )
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
