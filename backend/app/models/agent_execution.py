import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.types import UTCDateTime, utcnow


def new_execution_id() -> str:
    return str(uuid.uuid4())


class AgentExecution(Base):
    """One agent request and everything the orchestrator decided and did for it.

    Kept apart from session state: an execution only points at the session it worked on,
    and the session never points back. JSON columns hold the typed records of
    ``app.agents.schemas`` (classification, routing decisions, plans, step results,
    evaluation, result). ``snapshot`` holds the session's mixer settings from just before
    the first change, so an execution can be reverted.
    """

    __tablename__ = "agent_executions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_execution_id)
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    # History outlives a deleted session.
    session_id: Mapped[int | None] = mapped_column(
        ForeignKey("audio_sessions.id", ondelete="SET NULL"), index=True
    )
    request: Mapped[str] = mapped_column(Text)
    mode: Mapped[str] = mapped_column(String(16))
    approval_mode: Mapped[str] = mapped_column(String(24))
    priority: Mapped[str] = mapped_column(String(8), default="normal")
    state: Mapped[str] = mapped_column(String(24), index=True)
    provider: Mapped[str | None] = mapped_column(String(16))
    model: Mapped[str | None] = mapped_column(String(200))
    classification: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    routing: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    analysis: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    # The current plan, and every plan of this execution (refinements, escalations).
    plan: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    plans: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    validation: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    validation_failures: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    evaluation: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    error: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    base_revision: Mapped[int | None] = mapped_column(Integer)
    output_revision: Mapped[int | None] = mapped_column(Integer)
    iterations: Mapped[int] = mapped_column(Integer, default=0)
    refinements: Mapped[int] = mapped_column(Integer, default=0)
    tool_calls: Mapped[int] = mapped_column(Integer, default=0)
    provider_calls: Mapped[int] = mapped_column(Integer, default=0)
    escalations: Mapped[int] = mapped_column(Integer, default=0)
    # Process running the execution, so a restart can tell it was interrupted.
    worker_pid: Mapped[int | None] = mapped_column(Integer)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, server_default=func.now(), onupdate=utcnow
    )
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    duration_ms: Mapped[float | None] = mapped_column(Float)

    events: Mapped[list["AgentExecutionEvent"]] = relationship(
        back_populates="execution",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="AgentExecutionEvent.seq",
    )


class AgentExecutionEvent(Base):
    """A structured event of an execution, in order (``seq`` starts at 1)."""

    __tablename__ = "agent_execution_events"
    __table_args__ = (UniqueConstraint("execution_id", "seq", name="uq_agent_event_seq"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    execution_id: Mapped[str] = mapped_column(
        ForeignKey("agent_executions.id", ondelete="CASCADE"), index=True
    )
    seq: Mapped[int] = mapped_column(Integer)
    type: Mapped[str] = mapped_column(String(48))
    state: Mapped[str] = mapped_column(String(24))
    message: Mapped[str] = mapped_column(Text)
    provider: Mapped[str | None] = mapped_column(String(16))
    model: Mapped[str | None] = mapped_column(String(200))
    tool: Mapped[str | None] = mapped_column(String(64))
    duration_ms: Mapped[float | None] = mapped_column(Float)
    progress: Mapped[float | None] = mapped_column(Float)
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, server_default=func.now()
    )

    execution: Mapped[AgentExecution] = relationship(back_populates="events")
