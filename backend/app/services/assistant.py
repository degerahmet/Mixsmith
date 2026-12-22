"""Assistant conversations: storage, running turns, and cancellation.

Conversations are JSON files in the project workspace, ``session/assistant/<id>.json``,
so they stay with the project (and go to trash with it) and need no migration.

A turn streams ``AgentEvent``s from the provider; this module records them into the
conversation as they pass and saves it when the turn ends, however it ends. One turn per
conversation runs at a time; ``cancel`` stops it.
"""

import logging
import os
import re
import tempfile
import threading
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy.orm import object_session

from app.agents import providers
from app.agents.base import (
    AgentError,
    AgentEvent,
    AgentTurn,
    AssistantMessage,
    CancelToken,
    Done,
    ErrorEvent,
    HistoryMessage,
    Notice,
    ProviderId,
    SessionStarted,
    TextDelta,
    ToolCallFinished,
    ToolCallStarted,
)
from app.agents.config import load_config
from app.models import Project
from app.schemas.assistant import (
    Conversation,
    ConversationDetail,
    ConversationMessage,
    ConversationSummary,
    MessageError,
    ToolCallRecord,
)
from app.schemas.project import ProjectSettings
from app.services import preferences
from app.services.workspace import workspace_path

logger = logging.getLogger(__name__)

FOLDER = Path("session") / "assistant"
CONVERSATION_ID = re.compile(r"^[0-9a-f]{32}$")
TITLE_CHARS = 60


class ConversationNotFoundError(Exception):
    pass


class TurnInProgressError(Exception):
    pass


_active: dict[str, CancelToken] = {}
_active_lock = threading.Lock()
_file_lock = threading.Lock()


def _now() -> datetime:
    return datetime.now(UTC)


def _folder(project: Project) -> Path:
    return workspace_path(project) / FOLDER


def _path(project: Project, conversation_id: str) -> Path:
    if not CONVERSATION_ID.fullmatch(conversation_id):
        raise ConversationNotFoundError(conversation_id)
    return _folder(project) / f"{conversation_id}.json"


def is_running(conversation_id: str) -> bool:
    with _active_lock:
        return conversation_id in _active


def load(project: Project, conversation_id: str) -> Conversation:
    path = _path(project, conversation_id)
    try:
        return Conversation.model_validate_json(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConversationNotFoundError(conversation_id) from None
    except (ValidationError, ValueError, OSError) as exc:
        logger.warning("Unreadable conversation %s: %s", path, exc)
        raise ConversationNotFoundError(conversation_id) from exc


def save(project: Project, conversation: Conversation) -> None:
    folder = _folder(project)
    folder.mkdir(parents=True, exist_ok=True)
    path = _path(project, conversation.id)
    with _file_lock:
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=".conv-", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(conversation.model_dump_json(indent=2))
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise


def detail(conversation: Conversation) -> ConversationDetail:
    return ConversationDetail(**conversation.model_dump(), running=is_running(conversation.id))


def list_conversations(project: Project) -> list[ConversationSummary]:
    folder = _folder(project)
    summaries = []
    for path in folder.glob("*.json") if folder.is_dir() else []:
        try:
            conv = Conversation.model_validate_json(path.read_text(encoding="utf-8"))
        except (ValidationError, ValueError, OSError):
            continue
        summaries.append(
            ConversationSummary(
                id=conv.id,
                provider=conv.provider,
                model=conv.model,
                title=conv.title,
                message_count=len(conv.messages),
                running=is_running(conv.id),
                created_at=conv.created_at,
                updated_at=conv.updated_at,
            )
        )
    summaries.sort(key=lambda s: s.updated_at, reverse=True)
    return summaries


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


def create(
    project: Project,
    *,
    provider: ProviderId | None = None,
    model: str | None = None,
    title: str | None = None,
) -> Conversation:
    chosen = resolve_provider(project, provider)
    now = _now()
    conversation = Conversation(
        id=uuid.uuid4().hex,
        project_id=project.id,
        provider=chosen,
        model=resolve_model(project, chosen, model),
        title=title or "New conversation",
        created_at=now,
        updated_at=now,
    )
    save(project, conversation)
    return conversation


def delete(project: Project, conversation_id: str) -> None:
    path = _path(project, conversation_id)
    if not path.exists():
        raise ConversationNotFoundError(conversation_id)
    cancel(conversation_id)
    path.unlink(missing_ok=True)


def cancel(conversation_id: str) -> bool:
    with _active_lock:
        token = _active.get(conversation_id)
    if token is None:
        return False
    token.cancel("user")
    return True


def check_ready(provider_id: ProviderId) -> None:
    """Raise ``AgentError`` if the provider cannot run a turn now."""
    provider = providers.get_provider(provider_id)
    status = providers.availability(provider, load_config())
    if not status.available:
        raise AgentError(
            status.error_code or "unavailable",
            status.message or f"{provider.info.name} is not available",
        )


def _preferences(project: Project) -> list[str]:
    db = object_session(project)
    return preferences.prompt_lines(db, project) if db is not None else []


def start_turn(project: Project, conversation_id: str, content: str) -> Iterator[str]:
    """Check everything that can fail up front, then return an NDJSON line iterator.

    Raises ``ConversationNotFoundError``, ``TurnInProgressError``, or ``AgentError`` before any
    output, so the API can answer with a proper status code.
    """
    conversation = load(project, conversation_id)
    check_ready(conversation.provider)
    token = CancelToken()
    with _active_lock:
        if conversation_id in _active:
            raise TurnInProgressError(conversation_id)
        _active[conversation_id] = token
    try:
        history = [
            HistoryMessage(role=m.role, content=m.content)
            for m in conversation.messages
            if m.content and m.status != "failed"
        ]
        user = ConversationMessage(
            id=uuid.uuid4().hex, role="user", content=content, created_at=_now()
        )
        conversation.messages.append(user)
        if conversation.title == "New conversation":
            conversation.title = content.strip().splitlines()[0][:TITLE_CHARS] or conversation.title
        conversation.updated_at = _now()
        save(project, conversation)
        model = resolve_model(project, conversation.provider, conversation.model)
        turn = AgentTurn(
            project_id=project.id,
            prompt=content,
            config=load_config(),
            model=model,
            history=history,
            provider_session_id=conversation.provider_session_id,
            conversation_id=conversation.id,
            preferences=_preferences(project),
        )
    except BaseException:
        with _active_lock:
            _active.pop(conversation_id, None)
        raise
    return _stream(project, conversation, turn, token)


def _stream(
    project: Project, conversation: Conversation, turn: AgentTurn, token: CancelToken
) -> Iterator[str]:
    provider = providers.get_provider(conversation.provider)
    reply = ConversationMessage(
        id=uuid.uuid4().hex, role="assistant", content="", created_at=_now()
    )
    record = _Recorder(conversation, reply)
    finished = False
    try:
        try:
            for event in provider.run_turn(turn, token):
                record.add(event)
                yield event.model_dump_json() + "\n"
                if isinstance(event, Done):
                    finished = True
                    break
        except AgentError as exc:
            for event in (exc.to_event(), Done(status="failed")):
                record.add(event)
                yield event.model_dump_json() + "\n"
            finished = True
        except Exception:
            logger.exception("Assistant turn failed")
            events: list[AgentEvent] = [
                ErrorEvent(code="provider_error", message="The assistant failed unexpectedly"),
                Done(status="failed"),
            ]
            for event in events:
                record.add(event)
                yield event.model_dump_json() + "\n"
            finished = True
        if not finished:
            # The provider ended without a Done; close the turn properly.
            status = "cancelled" if token.cancelled else "completed"
            done = Done(status=status)
            record.add(done)
            yield done.model_dump_json() + "\n"
    finally:
        # Runs on normal end and when the client disconnects (the generator is closed).
        token.cancel("user")
        if reply.status is None:
            reply.status = "cancelled"
        conversation.messages.append(reply)
        conversation.updated_at = _now()
        try:
            save(project, conversation)
        except Exception:
            logger.exception("Could not save conversation %s", conversation.id)
        with _active_lock:
            _active.pop(conversation.id, None)


class _Recorder:
    """Folds events into the assistant message and the conversation."""

    def __init__(self, conversation: Conversation, reply: ConversationMessage) -> None:
        self.conversation = conversation
        self.reply = reply
        self.final_texts: list[str] = []
        self.deltas: list[str] = []

    def add(self, event: AgentEvent) -> None:
        reply = self.reply
        if isinstance(event, SessionStarted):
            if event.provider_session_id:
                self.conversation.provider_session_id = event.provider_session_id
            if event.model and not self.conversation.model:
                self.conversation.model = event.model
        elif isinstance(event, TextDelta):
            self.deltas.append(event.text)
            reply.content = self._text()
        elif isinstance(event, AssistantMessage):
            self.final_texts.append(event.text)
            self.deltas = []
            reply.content = self._text()
        elif isinstance(event, ToolCallStarted):
            reply.tool_calls.append(
                ToolCallRecord(call_id=event.call_id, name=event.name, arguments=event.arguments)
            )
        elif isinstance(event, ToolCallFinished):
            for call in reversed(reply.tool_calls):
                if call.call_id == event.call_id:
                    call.ok, call.summary = event.ok, event.summary
                    break
            else:
                reply.tool_calls.append(
                    ToolCallRecord(
                        call_id=event.call_id, name=event.name, ok=event.ok, summary=event.summary
                    )
                )
        elif isinstance(event, Notice):
            reply.notices.append(event.message)
        elif isinstance(event, ErrorEvent):
            reply.error = MessageError(code=event.code, message=event.message)
        elif isinstance(event, Done):
            reply.status = event.status

    def _text(self) -> str:
        parts = [t for t in self.final_texts if t]
        pending = "".join(self.deltas)
        if pending:
            parts.append(pending)
        return "\n\n".join(parts)
