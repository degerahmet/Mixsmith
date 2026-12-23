from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import JSON, BigInteger, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.types import UTCDateTime, utcnow

if TYPE_CHECKING:
    from app.models.audio_session import AudioSession


class Track(Base):
    """An imported audio file or stem in a session, with its mixer settings.

    The file itself sits in the project's originals/ folder and is never modified.
    Everything that changes the sound (gain, pan, effects) is stored here and applied
    when rendering.
    """

    __tablename__ = "tracks"
    # Never hand a deleted track's id to a new track: snapshots, caches, and conversations
    # refer to tracks by id.
    __table_args__ = {"sqlite_autoincrement": True}  # noqa: RUF012

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("audio_sessions.id", ondelete="CASCADE"), index=True
    )
    # Order in the mixer, starting at 0.
    position: Mapped[int] = mapped_column(Integer, default=0)
    name: Mapped[str] = mapped_column(String(200))
    # Free-form stem role such as "vocals", "drums", or "bass".
    role: Mapped[str | None] = mapped_column(String(50))

    # The file: name as uploaded, and name inside originals/.
    source_filename: Mapped[str] = mapped_column(String(255))
    stored_filename: Mapped[str] = mapped_column(String(255))
    format: Mapped[str] = mapped_column(String(16))
    codec: Mapped[str] = mapped_column(String(64))
    sample_rate: Mapped[int] = mapped_column(Integer)
    channels: Mapped[int] = mapped_column(Integer)
    frames: Mapped[int] = mapped_column(BigInteger)
    duration_seconds: Mapped[float]
    bit_depth: Mapped[int | None] = mapped_column(Integer)
    file_size: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))

    # Mixer settings.
    start_offset_seconds: Mapped[float] = mapped_column(default=0.0, server_default="0")
    gain_db: Mapped[float] = mapped_column(default=0.0, server_default="0")
    pan: Mapped[float] = mapped_column(default=0.0, server_default="0")
    mute: Mapped[bool] = mapped_column(default=False, server_default="0")
    solo: Mapped[bool] = mapped_column(default=False, server_default="0")
    # Ordered effect chain, validated by app.audio.effects.parse_chain.
    effects: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)

    # Where the track goes after its fader: a bus of the session, or None for the master.
    output_bus: Mapped[str | None] = mapped_column(String(32))
    # Copies sent to other buses, validated by app.audio.routing.parse_sends.
    sends: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, server_default="[]")

    # Level changes over time, validated by app.audio.automation.parse_automation.
    automation: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, default=list, server_default="[]"
    )

    # Cached app.audio.analysis.AnalysisReport of the original file.
    analysis: Mapped[dict[str, Any] | None] = mapped_column(JSON)

    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, server_default=func.now(), onupdate=utcnow
    )

    session: Mapped["AudioSession"] = relationship(back_populates="tracks")
