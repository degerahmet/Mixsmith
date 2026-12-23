from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import JSON, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.types import UTCDateTime, utcnow

if TYPE_CHECKING:
    from app.models.project import Project
    from app.models.render import Render
    from app.models.track import Track


class AudioSession(Base):
    """One mix of a project, such as "Main mix" or "Radio edit".

    A session holds tracks, a master bus (gain plus an effect chain), and renders.
    """

    __tablename__ = "audio_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(200))
    notes: Mapped[str | None] = mapped_column(Text)
    sample_rate: Mapped[int] = mapped_column(Integer)
    bit_depth: Mapped[int] = mapped_column(Integer)
    tempo_bpm: Mapped[float | None]
    # Bumped by every change to the session, its tracks, or its master bus. Writers that
    # pass the revision they last read get a conflict instead of overwriting newer edits.
    revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    master_gain_db: Mapped[float] = mapped_column(default=0.0, server_default="0")
    # Ordered master effect chain, validated by app.audio.effects.parse_chain.
    master_effects: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, default=list, server_default="[]"
    )
    # Buses (groups and effect returns) that tracks can feed, validated by
    # app.audio.routing.parse_buses.
    buses: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, server_default="[]")
    # Sections the user named or moved (app.audio.structure.NamedSection). None uses the
    # estimated ones. They mark places in time and do not change the sound.
    sections: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON(none_as_null=True))
    # What an imported project held and what was not carried over
    # (app.importers.base.ImportReport). None for sessions built from plain files.
    import_report: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, server_default=func.now(), onupdate=utcnow
    )

    project: Mapped["Project"] = relationship(back_populates="sessions")
    tracks: Mapped[list["Track"]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="(Track.position, Track.id)",
    )
    renders: Mapped[list["Render"]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="Render.created_at.desc()",
    )
