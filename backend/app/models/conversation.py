import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, ForeignKey, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import UTCDateTime, utcnow


def new_id() -> str:
    return uuid.uuid4().hex


class AgentConversation(Base):
    """A conversation with the assistant about one project."""

    __tablename__ = "agent_conversations"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    provider: Mapped[str] = mapped_column(String(16))
    model: Mapped[str | None] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(String(200))
    # The provider's own id for the conversation (Codex thread id), to resume it.
    provider_session_id: Mapped[str | None] = mapped_column(String(200))
    # Token counts of that session when it last reported them. Codex reports session totals,
    # so a reply's own tokens are the difference. None: unknown.
    session_usage: Mapped[dict[str, Any] | None] = mapped_column(JSON(none_as_null=True))
    # Rolling summary of messages up to summary["through"] (app.agents.memory.Summary).
    summary: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, server_default=func.now()
    )


class AgentMessage(Base):
    """One message. An assistant message also keeps the tool calls made to write it."""

    __tablename__ = "agent_messages"
    __table_args__ = (
        UniqueConstraint("conversation_id", "position", name="uq_agent_message_position"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("agent_conversations.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(Text)
    # The run this message started (user) or was written by (assistant).
    run_id: Mapped[str | None] = mapped_column(String(32), index=True)
    status: Mapped[str | None] = mapped_column(String(16))
    selected_track_ids: Mapped[list[int]] = mapped_column(JSON, default=list)
    tool_calls: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    notices: Mapped[list[str]] = mapped_column(JSON, default=list)
    error: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, server_default=func.now()
    )


class AgentRun(Base):
    """One execution of the assistant: a user message being answered.

    ``snapshot`` holds the session as it was when the run started, so its changes can be
    rendered as "before" and undone. ``preview`` holds the result of the evaluation.
    """

    __tablename__ = "agent_runs"
    __table_args__ = (
        # Sending the same message twice (a retry after a lost response) starts one run.
        UniqueConstraint("conversation_id", "client_id", name="uq_agent_run_client_id"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("agent_conversations.id", ondelete="CASCADE"), index=True
    )
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    # History outlives a deleted session.
    session_id: Mapped[int | None] = mapped_column(
        ForeignKey("audio_sessions.id", ondelete="SET NULL")
    )
    client_id: Mapped[str] = mapped_column(String(64))
    provider: Mapped[str] = mapped_column(String(16))
    model: Mapped[str | None] = mapped_column(String(200))
    state: Mapped[str] = mapped_column(String(24), index=True)
    intents: Mapped[list[str]] = mapped_column(JSON, default=list)
    skills: Mapped[list[str]] = mapped_column(JSON, default=list)
    selected_track_ids: Mapped[list[int]] = mapped_column(JSON, default=list)
    base_revision: Mapped[int | None] = mapped_column(Integer)
    output_revision: Mapped[int | None] = mapped_column(Integer)
    # Session changes made by this run.
    changes: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    preview: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    # "accepted" or "rejected", once the user decided.
    decision: Mapped[str | None] = mapped_column(String(16))
    error: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    iterations: Mapped[int] = mapped_column(Integer, default=0)
    tool_calls: Mapped[int] = mapped_column(Integer, default=0)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    # Process running it, so a restart can tell it was interrupted.
    worker_pid: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, server_default=func.now()
    )
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class AgentRunEvent(Base):
    """A stored event of a run. Text deltas are not stored: message.completed has the text."""

    __tablename__ = "agent_run_events"
    __table_args__ = (UniqueConstraint("run_id", "seq", name="uq_agent_run_event_seq"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("agent_runs.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    type: Mapped[str] = mapped_column(String(48))
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, server_default=func.now()
    )


class AgentPreference(Base):
    """A musical preference. Found in a message it is only "proposed"; the assistant uses
    it after the user confirms it. Without a project it applies to every project."""

    __tablename__ = "agent_preferences"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    project_id: Mapped[str | None] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    text: Mapped[str] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(16))
    # Where it was found, for "you said this in ...".
    source_project_id: Mapped[str | None] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, server_default=func.now()
    )
