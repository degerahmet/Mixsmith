"""Assistant providers, their configuration, and per-project conversations.

A turn is ``POST .../conversations/{id}/messages``: it answers with an NDJSON stream of
events (``application/x-ndjson``), one JSON object per line, ending with ``done``.
Problems found before the stream starts (provider missing, not logged in, no consent,
a turn already running) are normal error responses with ``detail`` and ``code``.
"""

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response, status
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError

from app.agents import providers
from app.agents.base import AgentError, ModelList, ProviderId
from app.agents.config import AssistantConfig, AssistantConfigUpdate, load_config, update_config
from app.api.projects import get_project
from app.core.deps import SessionDep
from app.schemas.assistant import (
    AssistantOverview,
    CancelResult,
    ConversationCreate,
    ConversationDetail,
    ConversationSummary,
    MessageCreate,
    ProviderStatus,
)
from app.services import assistant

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
    409: {"description": "The provider is not ready, or a turn is already running"},
    503: {"description": "The provider is not installed or not running"},
}


def error_response(exc: AgentError) -> JSONResponse:
    return JSONResponse(
        status_code=ERROR_STATUS.get(exc.code, status.HTTP_502_BAD_GATEWAY),
        content={"detail": exc.message, "code": exc.code},
    )


def conversation_not_found() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")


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


# Conversations


@router.get(
    "/projects/{project_id}/assistant/conversations",
    response_model=list[ConversationSummary],
    summary="List a project's assistant conversations, most recent first",
    responses=ERRORS,
)
def list_conversations(project_id: str, db: SessionDep) -> list[ConversationSummary]:
    return assistant.list_conversations(get_project(db, project_id))


@router.post(
    "/projects/{project_id}/assistant/conversations",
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
        conversation = assistant.create(
            project, provider=payload.provider, model=payload.model, title=payload.title
        )
    except AgentError as exc:
        return error_response(exc)
    return assistant.detail(conversation)


@router.get(
    "/projects/{project_id}/assistant/conversations/{conversation_id}",
    response_model=ConversationDetail,
    summary="Read a conversation",
    responses=ERRORS,
)
def read_conversation(project_id: str, conversation_id: str, db: SessionDep) -> ConversationDetail:
    project = get_project(db, project_id)
    try:
        return assistant.detail(assistant.load(project, conversation_id))
    except assistant.ConversationNotFoundError:
        raise conversation_not_found() from None


@router.delete(
    "/projects/{project_id}/assistant/conversations/{conversation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a conversation (stops it first if it is running)",
    responses=ERRORS,
)
def delete_conversation(project_id: str, conversation_id: str, db: SessionDep) -> Response:
    project = get_project(db, project_id)
    try:
        assistant.delete(project, conversation_id)
    except assistant.ConversationNotFoundError:
        raise conversation_not_found() from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/projects/{project_id}/assistant/conversations/{conversation_id}/messages",
    summary="Send a message; streams the reply as NDJSON events",
    responses={
        **ERRORS,
        200: {
            "description": "One JSON event per line: session_started, text_delta, message, "
            "tool_call_started, tool_call_finished, notice, error, and a final done",
            "content": {"application/x-ndjson": {}},
        },
    },
)
def send_message(
    project_id: str, conversation_id: str, payload: MessageCreate, db: SessionDep
) -> Response:
    project = get_project(db, project_id)
    try:
        lines = assistant.start_turn(project, conversation_id, payload.content)
    except assistant.ConversationNotFoundError:
        raise conversation_not_found() from None
    except assistant.TurnInProgressError:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "The assistant is still answering the last message"
        ) from None
    except AgentError as exc:
        return error_response(exc)
    return StreamingResponse(
        lines,
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.post(
    "/projects/{project_id}/assistant/conversations/{conversation_id}/cancel",
    response_model=CancelResult,
    summary="Stop the reply being written",
    responses=ERRORS,
)
def cancel_turn(project_id: str, conversation_id: str, db: SessionDep) -> CancelResult:
    project = get_project(db, project_id)
    try:
        assistant.load(project, conversation_id)
    except assistant.ConversationNotFoundError:
        raise conversation_not_found() from None
    return CancelResult(cancelled=assistant.cancel(conversation_id))
