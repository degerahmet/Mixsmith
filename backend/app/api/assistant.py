"""Assistant providers, their configuration, and per-project conversations.

``POST .../conversations/{id}/messages`` saves the message and starts a run (202). The run
works in the background; ``GET .../runs/{run_id}/events`` follows it as server-sent events
and can be reopened at any time with the last event id seen. Closing the stream never stops
a run; ``POST .../runs/{run_id}/cancel`` does. Problems found before a run starts (provider
missing, not logged in, no consent, already working) are normal error responses.
"""

import asyncio
import time
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Query, Response, status
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.agents import providers
from app.agents.base import AgentError, ModelList, ProviderId
from app.agents.config import AssistantConfig, AssistantConfigUpdate, load_config, update_config
from app.agents.run_events import RunEventLog, stored_events
from app.agents.runtime import RunConflictError, get_runtime
from app.agents.skills import get_skills
from app.api.projects import get_project
from app.core.deps import SessionDep
from app.models import AgentConversation, AgentRun, Project
from app.schemas.assistant import (
    AssistantOverview,
    CancelResult,
    ConversationCreate,
    ConversationDetail,
    ConversationSummary,
    ConversationUpdate,
    MessageAccepted,
    MessageCreate,
    PreferenceConfirm,
    PreferenceInfo,
    ProviderStatus,
    RunEvent,
    RunInfo,
    SkillInfo,
    ToolCallRecord,
)
from app.services import conversations

router = APIRouter(tags=["assistant"])

ERROR_STATUS = {
    "not_installed": status.HTTP_503_SERVICE_UNAVAILABLE,
    "unavailable": status.HTTP_503_SERVICE_UNAVAILABLE,
    "timeout": status.HTTP_504_GATEWAY_TIMEOUT,
    "unsupported_version": status.HTTP_409_CONFLICT,
    "not_authenticated": status.HTTP_409_CONFLICT,
    "consent_required": status.HTTP_409_CONFLICT,
    "rate_limited": status.HTTP_429_TOO_MANY_REQUESTS,
    "model_not_found": status.HTTP_404_NOT_FOUND,
    "invalid_request": status.HTTP_400_BAD_REQUEST,
}

ERRORS: dict[int | str, dict[str, object]] = {
    404: {"description": "Project or conversation not found"},
    409: {"description": "The provider is not ready, or a run is already active"},
    503: {"description": "The provider is not installed or not running"},
}


def error_response(exc: AgentError) -> JSONResponse:
    return JSONResponse(
        status_code=ERROR_STATUS.get(exc.code, status.HTTP_502_BAD_GATEWAY),
        content={"detail": exc.message, "code": exc.code},
    )


def find_conversation(db: Session, project: Project, conversation_id: str) -> AgentConversation:
    try:
        return conversations.get(db, project, conversation_id)
    except conversations.ConversationNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found") from None


def find_run(db: Session, project: Project, conversation_id: str, run_id: str) -> AgentRun:
    try:
        return conversations.get_run(db, project, conversation_id, run_id)
    except conversations.RunNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Run not found") from None


# Providers and configuration


@router.get(
    "/assistant",
    response_model=AssistantOverview,
    summary="Providers, whether each works on this machine, and the configuration",
)
def overview(refresh: Annotated[bool, Query()] = False) -> AssistantOverview:
    config = load_config()
    return AssistantOverview(
        providers=[
            ProviderStatus(
                info=p.info, availability=providers.availability(p, config, refresh=refresh)
            )
            for p in providers.all_providers()
        ],
        config=config,
    )


@router.get(
    "/assistant/providers/{provider_id}/models",
    response_model=ModelList,
    summary="Models a provider offers (Ollama: installed models)",
    responses=ERRORS,
)
def list_models(provider_id: ProviderId) -> ModelList | JSONResponse:
    try:
        return providers.get_provider(provider_id).list_models(load_config())
    except AgentError as exc:
        return error_response(exc)


@router.get("/assistant/config", response_model=AssistantConfig, summary="Assistant settings")
def read_config() -> AssistantConfig:
    return load_config()


@router.patch(
    "/assistant/config",
    response_model=AssistantConfig,
    summary="Change some assistant settings",
)
def change_config(payload: AssistantConfigUpdate) -> AssistantConfig:
    try:
        config = update_config(payload)
    except ValidationError as exc:
        # The merged settings are validated again (for example the Ollama URL).
        first = exc.errors()[0]
        field = ".".join(str(part) for part in first["loc"])
        message = str(first["msg"]).removeprefix("Value error, ")
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"{field}: {message}" if field else message
        ) from exc
    providers.clear_cache()
    return config


@router.get(
    "/assistant/skills",
    response_model=list[SkillInfo],
    summary="The audio engineering skills the assistant can use",
)
def list_skills() -> list[SkillInfo]:
    return [
        SkillInfo(
            name=skill.name,
            title=skill.title,
            description=skill.description,
            tools=list(skill.tools),
        )
        for skill in get_skills().all()
    ]


# Conversations

CONVERSATIONS = "/projects/{project_id}/assistant/conversations"


@router.get(
    CONVERSATIONS,
    response_model=list[ConversationSummary],
    summary="List a project's assistant conversations, most recent first",
    responses=ERRORS,
)
def list_conversations(project_id: str, db: SessionDep) -> list[ConversationSummary]:
    return conversations.list_conversations(db, get_project(db, project_id))


@router.post(
    CONVERSATIONS,
    response_model=ConversationDetail,
    status_code=status.HTTP_201_CREATED,
    summary="Start a conversation with the project's assistant",
    responses=ERRORS,
)
def create_conversation(
    project_id: str, payload: ConversationCreate, db: SessionDep
) -> ConversationDetail | JSONResponse:
    project = get_project(db, project_id)
    try:
        conversation = conversations.create(
            db, project, provider=payload.provider, model=payload.model, title=payload.title
        )
    except AgentError as exc:
        return error_response(exc)
    return conversations.detail(db, conversation)


@router.get(
    CONVERSATIONS + "/{conversation_id}",
    response_model=ConversationDetail,
    summary="Read a conversation with its messages and runs",
    responses=ERRORS,
)
def read_conversation(project_id: str, conversation_id: str, db: SessionDep) -> ConversationDetail:
    project = get_project(db, project_id)
    return conversations.detail(db, find_conversation(db, project, conversation_id))


@router.patch(
    CONVERSATIONS + "/{conversation_id}",
    response_model=ConversationDetail,
    summary="Rename a conversation",
    responses=ERRORS,
)
def rename_conversation(
    project_id: str, conversation_id: str, payload: ConversationUpdate, db: SessionDep
) -> ConversationDetail:
    project = get_project(db, project_id)
    row = find_conversation(db, project, conversation_id)
    conversations.rename(db, row, payload.title)
    return conversations.detail(db, row)


@router.delete(
    CONVERSATIONS + "/{conversation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a conversation (stops it first if it is running)",
    responses=ERRORS,
)
def delete_conversation(project_id: str, conversation_id: str, db: SessionDep) -> Response:
    project = get_project(db, project_id)
    row = find_conversation(db, project, conversation_id)
    get_runtime().cancel_conversation(conversation_id, wait=5.0)
    db.refresh(row)
    conversations.delete(db, project, row)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    CONVERSATIONS + "/{conversation_id}/tools",
    response_model=list[ToolCallRecord],
    summary="Every tool call of a conversation, oldest first",
    responses=ERRORS,
)
def tool_history(project_id: str, conversation_id: str, db: SessionDep) -> list[ToolCallRecord]:
    project = get_project(db, project_id)
    find_conversation(db, project, conversation_id)
    return [
        ToolCallRecord.model_validate(call)
        for message in conversations.messages(db, conversation_id)
        for call in message.tool_calls or []
    ]


@router.post(
    CONVERSATIONS + "/{conversation_id}/messages",
    response_model=MessageAccepted,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Send a message and start answering it",
    responses=ERRORS,
)
def send_message(
    project_id: str, conversation_id: str, payload: MessageCreate, db: SessionDep
) -> MessageAccepted | JSONResponse:
    project = get_project(db, project_id)
    conversation = find_conversation(db, project, conversation_id)
    if not payload.content.strip():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Write a message first")
    try:
        run, message, duplicate = get_runtime().start(
            db,
            project,
            conversation,
            payload.content,
            client_id=payload.client_id,
            session_id=payload.session_id,
            selected_track_ids=payload.selected_track_ids,
        )
    except AgentError as exc:
        return error_response(exc)
    except LookupError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc.args[0])) from None
    except RunConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    return MessageAccepted(
        message=conversations.message_info(message),
        run=conversations.run_info(db, run),
        duplicate=duplicate,
    )


@router.post(
    CONVERSATIONS + "/{conversation_id}/cancel",
    response_model=CancelResult,
    summary="Stop whatever the conversation is doing",
    responses=ERRORS,
)
def cancel_conversation(project_id: str, conversation_id: str, db: SessionDep) -> CancelResult:
    project = get_project(db, project_id)
    find_conversation(db, project, conversation_id)
    return CancelResult(cancelled=get_runtime().cancel_conversation(conversation_id))


# Runs


@router.get(
    CONVERSATIONS + "/{conversation_id}/runs/{run_id}",
    response_model=RunInfo,
    summary="A run's state, changes, and preview",
    responses=ERRORS,
)
def read_run(project_id: str, conversation_id: str, run_id: str, db: SessionDep) -> RunInfo:
    project = get_project(db, project_id)
    return conversations.run_info(db, find_run(db, project, conversation_id, run_id))


@router.post(
    CONVERSATIONS + "/{conversation_id}/runs/{run_id}/cancel",
    response_model=CancelResult,
    summary="Stop a run",
    responses=ERRORS,
)
def cancel_run(project_id: str, conversation_id: str, run_id: str, db: SessionDep) -> CancelResult:
    project = get_project(db, project_id)
    find_run(db, project, conversation_id, run_id)
    return CancelResult(cancelled=get_runtime().cancel_run(run_id))


@router.post(
    CONVERSATIONS + "/{conversation_id}/runs/{run_id}/accept",
    response_model=RunInfo,
    summary="Keep a run's changes",
    responses=ERRORS,
)
def accept_run(project_id: str, conversation_id: str, run_id: str, db: SessionDep) -> RunInfo:
    project = get_project(db, project_id)
    run = find_run(db, project, conversation_id, run_id)
    try:
        return conversations.run_info(db, get_runtime().accept(db, run))
    except RunConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None


@router.post(
    CONVERSATIONS + "/{conversation_id}/runs/{run_id}/reject",
    response_model=RunInfo,
    summary="Undo a run's changes (refused if the session changed since)",
    responses=ERRORS,
)
def reject_run(project_id: str, conversation_id: str, run_id: str, db: SessionDep) -> RunInfo:
    project = get_project(db, project_id)
    run = find_run(db, project, conversation_id, run_id)
    try:
        return conversations.run_info(db, get_runtime().reject(db, project, run))
    except RunConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None


POLL_SECONDS = 0.05
KEEPALIVE_SECONDS = 15.0


def sse(event: RunEvent) -> str:
    return f"id: {event.seq}\nevent: {event.type}\ndata: {event.model_dump_json()}\n\n"


async def follow(log: RunEventLog, after: int) -> AsyncIterator[str]:
    quiet_since = time.monotonic()
    while True:
        # Read before the events: everything is logged before the log closes.
        closed = log.closed
        for event in log.after(after):
            after = event.seq
            quiet_since = time.monotonic()
            yield sse(event)
        if closed:
            return
        if time.monotonic() - quiet_since >= KEEPALIVE_SECONDS:
            quiet_since = time.monotonic()
            yield ": still working\n\n"
        await asyncio.sleep(POLL_SECONDS)


async def replay(events: list[RunEvent]) -> AsyncIterator[str]:
    for event in events:
        yield sse(event)


@router.get(
    CONVERSATIONS + "/{conversation_id}/runs/{run_id}/events",
    summary="Follow a run as server-sent events",
    responses={
        **ERRORS,
        200: {
            "description": "Events with increasing ids, ending with run.completed, "
            "run.cancelled, or run.failed. Reopen with Last-Event-ID (or ?after=) to continue.",
            "content": {"text/event-stream": {}},
        },
    },
)
def run_events(
    project_id: str,
    conversation_id: str,
    run_id: str,
    db: SessionDep,
    after: Annotated[int, Query(ge=0)] = 0,
    last_event_id: Annotated[str | None, Header()] = None,
) -> StreamingResponse:
    project = get_project(db, project_id)
    find_run(db, project, conversation_id, run_id)
    if last_event_id is not None and last_event_id.isdigit():
        after = max(after, int(last_event_id))
    log = get_runtime().events.get(run_id)
    body = follow(log, after) if log is not None else replay(stored_events(db, run_id, after))
    return StreamingResponse(
        body,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


# Preferences


@router.get(
    "/projects/{project_id}/assistant/preferences",
    response_model=list[PreferenceInfo],
    summary="Musical preferences: confirmed ones, and proposals waiting for the user",
    responses=ERRORS,
)
def list_preferences(project_id: str, db: SessionDep) -> list[PreferenceInfo]:
    project = get_project(db, project_id)
    return [conversations.preference_info(p) for p in conversations.list_preferences(db, project)]


@router.post(
    "/projects/{project_id}/assistant/preferences/{preference_id}/confirm",
    response_model=PreferenceInfo,
    summary="Let the assistant use a preference, in this project or in all of them",
    responses=ERRORS,
)
def confirm_preference(
    project_id: str, preference_id: str, payload: PreferenceConfirm, db: SessionDep
) -> PreferenceInfo:
    project = get_project(db, project_id)
    row = conversations.get_preference(db, project, preference_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Preference not found")
    row.status = "confirmed"
    row.project_id = None if payload.scope == "global" else project.id
    if payload.text:
        row.text = payload.text
    db.commit()
    return conversations.preference_info(row)


@router.delete(
    "/projects/{project_id}/assistant/preferences/{preference_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Dismiss a proposal or forget a preference",
    responses=ERRORS,
)
def delete_preference(project_id: str, preference_id: str, db: SessionDep) -> Response:
    project = get_project(db, project_id)
    row = conversations.get_preference(db, project, preference_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Preference not found")
    db.delete(row)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
