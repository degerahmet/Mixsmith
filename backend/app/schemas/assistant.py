from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.agents.base import AgentErrorCode, Availability, ProviderId, ProviderInfo
from app.agents.config import AssistantConfig

MAX_MESSAGE_CHARS = 8000

RunState = Literal[
    "preparing_context",
    "analyzing",
    "planning",
    "executing_tool",
    "rendering",
    "evaluating",
    "awaiting_review",
    "completed",
    "cancelled",
    "failed",
]
Decision = Literal["accepted", "rejected"]


class ProviderStatus(BaseModel):
    info: ProviderInfo
    availability: Availability


class AssistantOverview(BaseModel):
    providers: list[ProviderStatus]
    config: AssistantConfig


class SkillInfo(BaseModel):
    name: str
    title: str
    description: str
    tools: list[str]


class ToolCallRecord(BaseModel):
    call_id: str
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    ok: bool | None = None
    summary: str | None = None


class MessageError(BaseModel):
    code: AgentErrorCode
    message: str
    retryable: bool = False


# Runs


class TrackRef(BaseModel):
    id: int
    name: str


class RunChange(BaseModel):
    """One session change a run made."""

    tool: str
    track_id: int | None = None
    # A readable line, such as "Vocals: fader to -3 dB".
    text: str


class PreviewCheck(BaseModel):
    name: str
    passed: bool
    message: str


class RunPreview(BaseModel):
    """What a run's changes did, measured on two renders of the same stretch of the mix."""

    before_render_id: str | None = None
    after_render_id: str | None = None
    # Session revisions the two sides were rendered from.
    before_revision: int
    after_revision: int
    start_seconds: float
    duration_seconds: float
    affected_tracks: list[TrackRef] = Field(default_factory=list)
    changes: list[str] = Field(default_factory=list)
    before: dict[str, Any] = Field(default_factory=dict)
    after: dict[str, Any] = Field(default_factory=dict)
    checks: list[PreviewCheck] = Field(default_factory=list)
    passed: bool | None = None
    # Why there are no measurements, if rendering failed.
    problem: str | None = None


class RunInfo(BaseModel):
    id: str
    conversation_id: str
    project_id: str
    session_id: int | None
    provider: ProviderId
    model: str | None
    state: RunState
    active: bool
    intents: list[str]
    skills: list[str]
    selected_track_ids: list[int]
    base_revision: int | None
    output_revision: int | None
    changes: list[RunChange]
    preview: RunPreview | None
    decision: Decision | None
    # The changes can still be undone: nothing else changed the session since.
    can_undo: bool
    error: MessageError | None
    iterations: int
    tool_calls: int
    input_tokens: int | None
    output_tokens: int | None
    created_at: datetime
    finished_at: datetime | None


class RunEvent(BaseModel):
    """One numbered event of a run; ``seq`` is the SSE event id."""

    run_id: str
    seq: int
    type: str
    data: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


# Conversations


class ConversationMessage(BaseModel):
    id: str
    role: Literal["user", "assistant"]
    content: str
    created_at: datetime
    run_id: str | None = None
    status: Literal["completed", "cancelled", "failed"] | None = None
    selected_track_ids: list[int] = Field(default_factory=list)
    tool_calls: list[ToolCallRecord] = Field(default_factory=list)
    notices: list[str] = Field(default_factory=list)
    error: MessageError | None = None
    # Tokens the provider reported for the run that wrote this reply; None if it did not.
    input_tokens: int | None = None
    output_tokens: int | None = None


class ConversationSummary(BaseModel):
    id: str
    project_id: str
    provider: ProviderId
    model: str | None
    title: str
    message_count: int
    running: bool
    created_at: datetime
    updated_at: datetime


class ConversationDetail(ConversationSummary):
    # What older messages were condensed to, if they no longer fit the model's context.
    summary: str | None
    messages: list[ConversationMessage]
    # Runs of this conversation that changed the session or are still active, oldest first.
    runs: list[RunInfo]
    active_run_id: str | None


class ConversationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    # Omit to use the project's ai_provider setting.
    provider: ProviderId | None = None
    # Omit to use the project's (Ollama) or Settings' (Codex) model.
    model: str | None = Field(default=None, max_length=200)
    title: str | None = Field(default=None, max_length=200)


class ConversationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=200)


class MessageCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)
    # Chosen by the client. Sending the same id again returns the run it already started.
    client_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{8,64}$")
    # Omit to use the project's first session.
    session_id: int | None = Field(default=None, ge=1)
    selected_track_ids: list[int] = Field(default_factory=list, max_length=128)


class MessageAccepted(BaseModel):
    message: ConversationMessage
    run: RunInfo
    # True if this client_id had already started the run.
    duplicate: bool = False


class CancelResult(BaseModel):
    cancelled: bool


# Preferences


class PreferenceInfo(BaseModel):
    id: str
    text: str
    status: Literal["proposed", "confirmed"]
    # None: applies to every project.
    project_id: str | None
    created_at: datetime


class PreferenceConfirm(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    scope: Literal["project", "global"] = "project"
    # Set to correct the wording before saving it.
    text: str | None = Field(default=None, min_length=1, max_length=300)
