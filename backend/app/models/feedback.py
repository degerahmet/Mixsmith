import uuid
from datetime import datetime

from sqlalchemy import JSON, ForeignKey, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import UTCDateTime, utcnow


def new_feedback_id() -> str:
    return str(uuid.uuid4())


class Feedback(Base):
    """What the user thought of an assistant reply or a rendered version. Stays local."""

    __tablename__ = "feedback"
    __table_args__ = (
        UniqueConstraint("project_id", "target_type", "target_id", name="uq_feedback_target"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_feedback_id)
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    target_type: Mapped[str] = mapped_column(String(16))  # message | render | revision
    target_id: Mapped[str] = mapped_column(String(64))
    # Context resolved by the server when the feedback is saved.
    conversation_id: Mapped[str | None] = mapped_column(String(64))
    execution_id: Mapped[str | None] = mapped_column(String(36))
    revision_id: Mapped[str | None] = mapped_column(
        ForeignKey("session_revisions.id", ondelete="SET NULL")
    )
    rating: Mapped[str] = mapped_column(String(8))  # like | dislike
    # "creative" is about the sound; "technical" is about something that did not work.
    kind: Mapped[str] = mapped_column(String(16), default="creative")
    comment: Mapped[str] = mapped_column(Text, default="")
    # Explicit wishes such as "reverb:less". Only these can suggest a preference.
    wishes: Mapped[list[str]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, server_default=func.now(), onupdate=utcnow
    )
