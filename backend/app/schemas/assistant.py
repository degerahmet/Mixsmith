from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.agents.base import AgentErrorCode, Availability, ProviderId, ProviderInfo
from app.agents.config import AssistantConfig

MAX_MESSAGE_CHARS = 8000


class ProviderStatus(BaseModel):
    info: ProviderInfo
    availability: Availability


class AssistantOverview(BaseModel):
    providers: list[ProviderStatus]
    config: AssistantConfig


class ToolCallRecord(BaseModel):
    call_id: str
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    ok: bool | None = None
    summary: str | None = None


class MessageError(BaseModel):
    code: AgentErrorCode
    message: str


class ConversationMessage(BaseModel):
    id: str
    role: Literal["user", "assistant"]
    content: str
    created_at: datetime
    status: Literal["completed", "cancelled", "failed"] | None = None
    tool_calls: list[ToolCallRecord] = Field(default_factory=list)
    notices: list[str] = Field(default_factory=list)
    error: MessageError | None = None


class Conversation(BaseModel):
    id: str
    project_id: str
    provider: ProviderId
    model: str | None
    title: str
    # Codex thread id, so the next turn resumes the same Codex session.
    provider_session_id: str | None = None
    created_at: datetime
    updated_at: datetime
    messages: list[ConversationMessage] = Field(default_factory=list)


class ConversationSummary(BaseModel):
    id: str
    provider: ProviderId
    model: str | None
    title: str
    message_count: int
    running: bool
    created_at: datetime
    updated_at: datetime


class ConversationDetail(Conversation):
    running: bool


class ConversationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    # Omit to use the project's ai_provider setting.
    provider: ProviderId | None = None
    # Omit to use the project's (Ollama) or Settings' (Codex) model.
    model: str | None = Field(default=None, max_length=200)
    title: str | None = Field(default=None, max_length=200)


class MessageCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)


class CancelResult(BaseModel):
    cancelled: bool
