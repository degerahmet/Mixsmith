"""Assistant conversations, runs, and preferences in the database.

Everything is looked up through its project, so one project can never read or change
another's. Running a message is ``app.agents.runtime``; this module only reads and writes
rows. Conversations saved as JSON files by earlier versions are imported once.
"""

import logging
import os
import re
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, cast

from pydantic import BaseModel, ValidationError
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.agents.base import AgentError, ProviderId
from app.agents.config import load_config
from app.agents.memory import Summary
from app.db.types import utcnow
from app.models import (
    AgentConversation,
    AgentMessage,
    AgentPreference,
    AgentRun,
    AgentRunEvent,
    AudioSession,
    Project,
)
from app.schemas.assistant import (
    ConversationDetail,
    ConversationMessage,
    ConversationSummary,
    MessageError,
    PreferenceInfo,
    RunChange,
    RunInfo,
    RunPreview,
)
from app.schemas.project import ProjectSettings
from app.services.workspace import workspace_path

logger = logging.getLogger(__name__)

DEFAULT_TITLE = "New conversation"
TITLE_CHARS = 60
ACTIVE_STATES = (
    "preparing_context",
    "analyzing",
    "planning",
    "executing_tool",
    "rendering",
    "evaluating",
)
LEGACY_FOLDER = Path("session") / "assistant"
LEGACY_FILE = re.compile(r"^([0-9a-f]{32})\.json$")


class ConversationNotFoundError(Exception):
    pass


class RunNotFoundError(Exception):
    pass


# Provider and model


def resolve_provider(project: Project, requested: ProviderId | None) -> ProviderId:
    if requested is not None:
        return requested
    choice = ProjectSettings.model_validate(project.settings or {}).ai_provider
    if choice == "none":
        raise AgentError(
            "invalid_request",
            "Choose an AI assistant for this project in Project settings first",
        )
    return choice


def resolve_model(project: Project, provider: ProviderId, requested: str | None) -> str | None:
    if requested:
        return requested
    config = load_config()
    if provider == "ollama":
        project_model = ProjectSettings.model_validate(project.settings or {}).ollama_model
        return project_model or config.ollama.model
    return config.codex.model


# Conversations


def create(
    db: Session,
    project: Project,
    *,
    provider: ProviderId | None = None,
    model: str | None = None,
    title: str | None = None,
) -> AgentConversation:
    chosen = resolve_provider(project, provider)
    row = AgentConversation(
        project_id=project.id,
        provider=chosen,
        model=resolve_model(project, chosen, model),
        title=title or DEFAULT_TITLE,
    )
    db.add(row)
    db.commit()
    return row


def get(db: Session, project: Project, conversation_id: str) -> AgentConversation:
    row = db.get(AgentConversation, conversation_id)
    if row is None or row.project_id != project.id:
        raise ConversationNotFoundError(conversation_id)
    return row


def rename(db: Session, row: AgentConversation, title: str) -> None:
    row.title = title
    db.commit()


def delete(db: Session, project: Project, row: AgentConversation) -> None:
    """Delete a conversation with its messages, runs, and events. Changes its runs made to
    the session stay."""
    conversation_id = row.id
    db.delete(row)
    db.commit()
    imported = workspace_path(project) / LEGACY_FOLDER / "imported" / f"{conversation_id}.json"
    imported.unlink(missing_ok=True)


def messages(db: Session, conversation_id: str) -> Sequence[AgentMessage]:
    return db.scalars(
        select(AgentMessage)
        .where(AgentMessage.conversation_id == conversation_id)
        .order_by(AgentMessage.position)
    ).all()


def next_position(db: Session, conversation_id: str) -> int:
    last = db.scalar(
        select(func.max(AgentMessage.position)).where(
            AgentMessage.conversation_id == conversation_id
        )
    )
    return (last or 0) + 1


def message_info(row: AgentMessage, run: AgentRun | None = None) -> ConversationMessage:
    """``run`` is the run that wrote the message, for its token counts."""
    return ConversationMessage.model_validate(
        {
            "id": row.id,
            "role": row.role,
            "content": row.content,
            "created_at": row.created_at,
            "run_id": row.run_id,
            "status": row.status,
            "selected_track_ids": row.selected_track_ids or [],
            "tool_calls": row.tool_calls or [],
            "notices": row.notices or [],
            "error": row.error,
            "input_tokens": run.input_tokens if run else None,
            "output_tokens": run.output_tokens if run else None,
        }
    )


def _summary_fields(row: AgentConversation, count: int, running: bool) -> dict[str, Any]:
    return {
        "id": row.id,
        "project_id": row.project_id,
        "provider": row.provider,
        "model": row.model,
        "title": row.title,
        "message_count": count,
        "running": running,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


def list_conversations(db: Session, project: Project) -> list[ConversationSummary]:
    import_legacy(db, project)
    counts = {
        conversation_id: count
        for conversation_id, count in db.execute(
            select(AgentMessage.conversation_id, func.count()).group_by(
                AgentMessage.conversation_id
            )
        )
    }
    active = set(
        db.scalars(
            select(AgentRun.conversation_id).where(
                AgentRun.project_id == project.id, AgentRun.state.in_(ACTIVE_STATES)
            )
        )
    )
    rows = db.scalars(
        select(AgentConversation)
        .where(AgentConversation.project_id == project.id)
        .order_by(AgentConversation.updated_at.desc(), AgentConversation.id)
    )
    return [
        ConversationSummary.model_validate(
            _summary_fields(row, counts.get(row.id, 0), row.id in active)
        )
        for row in rows
    ]


def detail(db: Session, row: AgentConversation) -> ConversationDetail:
    items = messages(db, row.id)
    runs = db.scalars(
        select(AgentRun)
        .where(AgentRun.conversation_id == row.id)
        .order_by(AgentRun.created_at, AgentRun.id)
    ).all()
    by_id = {run.id: run for run in runs}
    active = next((run.id for run in runs if run.state in ACTIVE_STATES), None)
    summary = Summary.model_validate(row.summary).text() if row.summary else None
    return ConversationDetail.model_validate(
        {
            **_summary_fields(row, len(items), active is not None),
            "summary": summary or None,
            "messages": [
                message_info(item, by_id.get(item.run_id or "") if item.role != "user" else None)
                for item in items
            ],
            "runs": [run_info(db, run) for run in runs if run.changes or run.id == active],
            "active_run_id": active,
        }
    )


# Runs


def get_run(db: Session, project: Project, conversation_id: str, run_id: str) -> AgentRun:
    row = db.get(AgentRun, run_id)
    if row is None or row.project_id != project.id or row.conversation_id != conversation_id:
        raise RunNotFoundError(run_id)
    return row


def active_run(db: Session, project_id: str) -> AgentRun | None:
    return db.scalars(
        select(AgentRun)
        .where(AgentRun.project_id == project_id, AgentRun.state.in_(ACTIVE_STATES))
        .limit(1)
    ).first()


def only_change(run: AgentRun) -> bool:
    """True if nobody else changed the session while the run did. Every change is exactly
    one revision, so any other edit shows as a gap; undoing would take it along."""
    if run.snapshot is None or run.output_revision is None:
        return False
    base = int(run.snapshot["settings"]["revision"])
    return run.output_revision == base + len(run.changes or [])


def can_undo(db: Session, run: AgentRun) -> bool:
    if (
        not run.changes
        or run.snapshot is None
        or run.decision == "rejected"
        or run.state in ACTIVE_STATES
        or run.session_id is None
        or not only_change(run)
    ):
        return False
    current = db.scalar(select(AudioSession.revision).where(AudioSession.id == run.session_id))
    return current == run.output_revision


def run_info(db: Session, row: AgentRun) -> RunInfo:
    return RunInfo(
        id=row.id,
        conversation_id=row.conversation_id,
        project_id=row.project_id,
        session_id=row.session_id,
        provider=cast(ProviderId, row.provider),
        model=row.model,
        state=cast(Any, row.state),
        active=row.state in ACTIVE_STATES,
        intents=row.intents or [],
        skills=row.skills or [],
        selected_track_ids=row.selected_track_ids or [],
        base_revision=row.base_revision,
        output_revision=row.output_revision,
        changes=[
            RunChange(tool=c["tool"], track_id=c.get("track_id"), text=c["text"])
            for c in row.changes or []
        ],
        preview=RunPreview.model_validate(row.preview) if row.preview else None,
        decision=cast(Any, row.decision),
        can_undo=can_undo(db, row),
        error=MessageError.model_validate(row.error) if row.error else None,
        iterations=row.iterations,
        tool_calls=row.tool_calls,
        input_tokens=row.input_tokens,
        output_tokens=row.output_tokens,
        created_at=row.created_at,
        finished_at=row.finished_at,
    )


INTERRUPTED = {
    "code": "provider_error",
    "message": "Mixsmith stopped while the assistant was working. Changes it had already made "
    "are kept; undo them or send the message again.",
    "retryable": True,
}


def recover_interrupted(db: Session, is_active: Any) -> int:
    """Close runs whose process is gone. They are never resumed: resuming could repeat
    changes that were already made."""
    count = 0
    for run in db.scalars(select(AgentRun).where(AgentRun.state.in_(ACTIVE_STATES))).all():
        if run.worker_pid is not None and run.worker_pid != os.getpid():
            try:
                os.kill(run.worker_pid, 0)
                continue
            except ProcessLookupError:
                pass
            except PermissionError:
                continue
        elif is_active(run.id):
            continue
        run.state = "failed"
        run.error = INTERRUPTED
        run.finished_at = utcnow()
        reply = db.scalars(
            select(AgentMessage).where(
                AgentMessage.run_id == run.id, AgentMessage.role == "assistant"
            )
        ).first()
        if reply is not None:
            reply.status, reply.error = "failed", INTERRUPTED
        last = db.scalar(select(func.max(AgentRunEvent.seq)).where(AgentRunEvent.run_id == run.id))
        # Past any deltas a client may have seen, which are not stored.
        db.add(
            AgentRunEvent(
                run_id=run.id,
                seq=(last or 0) + 100_000,
                type="run.failed",
                data={"state": "failed", "error": INTERRUPTED, "changes": len(run.changes or [])},
            )
        )
        count += 1
    db.commit()
    return count


# Preferences


def preference_info(row: AgentPreference) -> PreferenceInfo:
    return PreferenceInfo(
        id=row.id,
        text=row.text,
        status=cast(Any, row.status),
        project_id=row.project_id,
        created_at=row.created_at,
    )


def list_preferences(db: Session, project: Project) -> list[AgentPreference]:
    """This project's preferences first, then the ones for every project."""
    rows = db.scalars(
        select(AgentPreference)
        .where(or_(AgentPreference.project_id == project.id, AgentPreference.project_id.is_(None)))
        .order_by(AgentPreference.created_at)
    ).all()
    return sorted(rows, key=lambda row: row.project_id is None)


def get_preference(db: Session, project: Project, preference_id: str) -> AgentPreference | None:
    row = db.get(AgentPreference, preference_id)
    return row if row is not None and row.project_id in (project.id, None) else None


def propose_preference(db: Session, project_id: str, text: str) -> AgentPreference | None:
    """Save a preference as proposed, unless the same text is known already."""
    known = db.scalars(
        select(AgentPreference).where(
            func.lower(AgentPreference.text) == text.lower(),
            or_(AgentPreference.project_id == project_id, AgentPreference.project_id.is_(None)),
        )
    ).first()
    if known is not None:
        return None
    row = AgentPreference(
        project_id=project_id, text=text, status="proposed", source_project_id=project_id
    )
    db.add(row)
    db.commit()
    return row


# Import of conversations saved as files


class _LegacyMessage(BaseModel):
    id: str
    role: str
    content: str
    created_at: datetime
    status: str | None = None
    tool_calls: list[dict[str, Any]] = []
    notices: list[str] = []
    error: dict[str, Any] | None = None


class _LegacyConversation(BaseModel):
    id: str
    provider: ProviderId
    model: str | None = None
    title: str
    provider_session_id: str | None = None
    created_at: datetime
    updated_at: datetime
    messages: list[_LegacyMessage] = []


def import_legacy(db: Session, project: Project) -> int:
    """Copy ``session/assistant/<id>.json`` files into the database, once. Imported files
    move to ``session/assistant/imported/``; unreadable ones stay where they are."""
    folder = workspace_path(project) / LEGACY_FOLDER
    if not folder.is_dir():
        return 0
    count = 0
    for path in sorted(folder.glob("*.json")):
        if not LEGACY_FILE.match(path.name):
            continue
        try:
            data = _LegacyConversation.model_validate_json(path.read_text(encoding="utf-8"))
        except (ValidationError, ValueError, OSError):
            logger.warning("Skipping an unreadable conversation file: %s", path.name)
            continue
        if data.id != path.stem:
            continue
        if db.get(AgentConversation, data.id) is None:
            db.add(
                AgentConversation(
                    id=data.id,
                    project_id=project.id,
                    provider=data.provider,
                    model=data.model,
                    title=data.title[:200],
                    provider_session_id=data.provider_session_id,
                    created_at=data.created_at,
                    updated_at=data.updated_at,
                )
            )
            db.flush()
            for position, item in enumerate(data.messages, start=1):
                db.add(
                    AgentMessage(
                        id=item.id,
                        conversation_id=data.id,
                        position=position,
                        role=item.role,
                        content=item.content,
                        status=item.status,
                        tool_calls=item.tool_calls,
                        notices=item.notices,
                        error=item.error,
                        created_at=item.created_at,
                    )
                )
            db.commit()
            count += 1
        target = folder / "imported"
        target.mkdir(exist_ok=True)
        os.replace(path, target / path.name)
    return count
