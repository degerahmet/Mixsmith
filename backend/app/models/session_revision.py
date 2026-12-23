import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, ForeignKey, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import UTCDateTime, utcnow


def new_revision_id() -> str:
    return str(uuid.uuid4())


class SessionRevision(Base):
    """One entry in a session's history: the complete mixer state after a change.

    ``number`` equals ``AudioSession.revision`` at that moment, so the highest number is
    the current state. ``parent_id`` links to the entry the change was made from; restoring
    an older entry adds a new one whose parent is that older entry, which starts a branch
    and leaves everything made in between in place.
    """

    __tablename__ = "session_revisions"
    __table_args__ = (
        UniqueConstraint("session_id", "number", name="uq_session_revision_number"),
        UniqueConstraint("session_id", "request_id", name="uq_session_revision_request"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_revision_id)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("audio_sessions.id", ondelete="CASCADE"), index=True
    )
    number: Mapped[int] = mapped_column(Integer)
    parent_id: Mapped[str | None] = mapped_column(
        ForeignKey("session_revisions.id", ondelete="SET NULL"), index=True
    )
    kind: Mapped[str] = mapped_column(String(16))  # baseline | import | edit | restore
    author: Mapped[str] = mapped_column(String(16))  # user | agent
    # A name the user gave this version. None shows the summary instead.
    label: Mapped[str | None] = mapped_column(String(200))
    summary: Mapped[str] = mapped_column(String(300))
    # One line per setting that changed.
    changes: Mapped[list[str]] = mapped_column(JSON, default=list)
    # Settings touched, such as "track:<file>:gain_db". Joins quick repeats of one gesture.
    scope: Mapped[list[str]] = mapped_column(JSON, default=list)
    explanation: Mapped[str | None] = mapped_column(Text)
    # Complete state: tracks with source identity, chains, master bus, session format.
    state: Mapped[dict[str, Any]] = mapped_column(JSON)
    state_hash: Mapped[str] = mapped_column(String(64))
    # Key measurements of the last whole-session render of this state. Outlives the file.
    metrics: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    decision: Mapped[str | None] = mapped_column(String(16))  # accepted | rejected
    execution_id: Mapped[str | None] = mapped_column(String(36))
    # Client-chosen key that makes a repeated restore request harmless.
    request_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, server_default=func.now()
    )
