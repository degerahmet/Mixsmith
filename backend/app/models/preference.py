from datetime import datetime

from sqlalchemy import JSON, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import UTCDateTime, utcnow


class Preference(Base):
    """One line of the Personal Sound Profile, confirmed (or turned down) by the user.

    A row applies everywhere, to projects of one genre, or to one project.
    """

    __tablename__ = "preferences"
    __table_args__ = (UniqueConstraint("scope", "dimension", name="uq_preference_scope"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    # "global", "genre:<name>", or "project:<id>".
    scope: Mapped[str] = mapped_column(String(80), index=True)
    project_id: Mapped[str | None] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    genre: Mapped[str | None] = mapped_column(String(50))
    dimension: Mapped[str] = mapped_column(String(32))
    # -2 (much less) to 2 (much more). 0 means "leave it as it is".
    amount: Mapped[int] = mapped_column(Integer)
    note: Mapped[str] = mapped_column(String(300), default="")
    status: Mapped[str] = mapped_column(String(16), default="confirmed")  # confirmed | dismissed
    source: Mapped[str] = mapped_column(String(16), default="manual")  # manual | feedback
    # Feedback ids behind a suggestion the user confirmed or dismissed.
    evidence: Mapped[list[str]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, server_default=func.now(), onupdate=utcnow
    )
