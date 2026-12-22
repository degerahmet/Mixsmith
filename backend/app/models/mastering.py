import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.types import UTCDateTime, utcnow


def _new_id() -> str:
    return str(uuid.uuid4())


class MasteringSession(Base):
    """Mastering work on one source: a session's mix, a finished render, or a stereo track.

    The JSON columns hold models from ``app.audio.mastering`` and ``app.audio.premaster``.
    """

    __tablename__ = "mastering_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(16))  # preparing | ready | failed
    error: Mapped[str | None] = mapped_column(Text)
    source_kind: Mapped[str] = mapped_column(String(16))  # session | render | track
    # Ids without foreign keys: a master outlives the render or track it was made from,
    # and reports the missing source instead of disappearing with it.
    source_session_id: Mapped[int | None] = mapped_column(Integer)
    source_render_id: Mapped[str | None] = mapped_column(String(36))
    source_track_id: Mapped[int | None] = mapped_column(Integer)
    # Revision of the mix the audio was taken from.
    source_revision: Mapped[int | None] = mapped_column(Integer)
    # File facts of the source: format, sample rate, bit depth, length, sha256.
    source_info: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    source_analysis: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    reference_file: Mapped[str | None] = mapped_column(String(255))
    reference_options: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    # The full profile as it was when chosen, so later edits to it change nothing here.
    profile: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    controls: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    config: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    # Bumped by every change to the settings; writers may pass the one they last read.
    revision: Mapped[int] = mapped_column(Integer, default=1)
    # Earlier settings, newest last, for undo.
    history: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    worker_pid: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, server_default=func.now(), onupdate=utcnow
    )

    candidates: Mapped[list["MasteringCandidate"]] = relationship(
        back_populates="mastering",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="MasteringCandidate.created_at",
    )


class MasteringCandidate(Base):
    """One rendered version of a master, with the settings and measurements behind it."""

    __tablename__ = "mastering_candidates"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    mastering_id: Mapped[str] = mapped_column(
        ForeignKey("mastering_sessions.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(200))
    # queued | running | done | failed | cancelled
    status: Mapped[str] = mapped_column(String(16))
    # What a running job is doing: loading, processing, writing, measuring.
    stage: Mapped[str | None] = mapped_column(String(24))
    error: Mapped[str | None] = mapped_column(Text)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    # Set for previews of a region; their measurements do not describe the whole track.
    start_seconds: Mapped[float | None]
    duration_seconds: Mapped[float | None]
    source_revision: Mapped[int | None] = mapped_column(Integer)
    settings_revision: Mapped[int] = mapped_column(Integer)
    # Requested settings; replaced by the settings that produced the audio when done.
    config: Mapped[dict[str, Any]] = mapped_column(JSON)
    explanation: Mapped[str] = mapped_column(Text, default="")
    file_name: Mapped[str | None] = mapped_column(String(255))
    analysis: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    evaluation: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    gain_reduction: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    loudness: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    finalized_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    processing_seconds: Mapped[float | None]
    worker_pid: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, server_default=func.now()
    )
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    mastering: Mapped[MasteringSession] = relationship(back_populates="candidates")
    exports: Mapped[list["MasteringExport"]] = relationship(
        back_populates="candidate",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="MasteringExport.created_at",
    )


class MasteringExport(Base):
    """A delivery file written to exports/ from a candidate, verified after encoding."""

    __tablename__ = "mastering_exports"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    candidate_id: Mapped[str] = mapped_column(
        ForeignKey("mastering_candidates.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[str] = mapped_column(String(16))
    stage: Mapped[str | None] = mapped_column(String(24))
    error: Mapped[str | None] = mapped_column(Text)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    format: Mapped[str] = mapped_column(String(8))
    sample_rate: Mapped[int] = mapped_column(Integer)
    # None for lossy formats.
    bit_depth: Mapped[int | None] = mapped_column(Integer)
    file_name: Mapped[str] = mapped_column(String(255))
    tags: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)
    # Measurements read back from the encoded file.
    verification: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    warnings: Mapped[list[str]] = mapped_column(JSON, default=list)
    worker_pid: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, server_default=func.now()
    )
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    candidate: Mapped[MasteringCandidate] = relationship(back_populates="exports")
