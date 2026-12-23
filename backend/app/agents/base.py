"""The interface every assistant provider implements, and the types they share.

A provider turns one user message into a stream of ``AgentEvent``s: text, tool calls
and their results, notices, errors, and a final ``done``. Providers are synchronous and
run on a worker thread; ``app.agents.runtime`` turns their events into run events.

Two providers exist (``app.agents.codex`` and ``app.agents.ollama``). They differ in one
way the user must always see: Codex sends prompts and tool results to OpenAI's cloud,
Ollama runs the model on this machine. ``ProviderInfo.inference`` carries that.
"""

import contextlib
import threading
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Annotated, Any, Literal

from pydantic import BaseModel, Field

from app.agents.config import AssistantConfig

if TYPE_CHECKING:
    from app.agents.toolbox import Toolbox

ProviderId = Literal["codex", "ollama"]
Inference = Literal["local", "cloud"]

AgentErrorCode = Literal[
    "not_installed",  # the CLI or service is missing
    "unavailable",  # installed but not reachable or not usable right now
    "unsupported_version",  # the installed version lacks a capability Mixsmith needs
    "not_authenticated",  # Codex is not logged in
    "consent_required",  # the user has not agreed to cloud inference
    "rate_limited",  # the provider refused because of usage limits
    "model_not_found",  # the chosen model is not installed or not offered
    "invalid_request",  # bad input from the caller
    "context_overflow",  # the conversation no longer fits the model's context
    "tool_loop_limit",  # the model kept calling tools past the configured bound
    "out_of_memory",  # the local model does not fit in memory
    "timeout",
    "cancelled",
    "provider_error",  # anything else the provider reported
]


class AgentError(Exception):
    """A failure the caller should show to the user, with a stable code."""

    def __init__(
        self, code: AgentErrorCode, message: str, *, retryable: bool = False, **details: Any
    ) -> None:
        super().__init__(message)
        self.code: AgentErrorCode = code
        self.message = message
        self.retryable = retryable
        self.details = details

    def to_event(self) -> "ErrorEvent":
        return ErrorEvent(
            code=self.code, message=self.message, retryable=self.retryable, details=self.details
        )


# Discovery


class ProviderInfo(BaseModel):
    id: ProviderId
    name: str
    inference: Inference
    summary: str
    # What leaves this machine when this provider is used. Shown in the UI.
    data_notice: str


class Availability(BaseModel):
    available: bool
    installed: bool
    version: str | None = None
    # Where the provider was found: an executable path or a service URL.
    location: str | None = None
    authenticated: bool | None = None
    auth_method: str | None = None
    error_code: AgentErrorCode | None = None
    message: str | None = None
    # Capability name -> supported, as detected on this machine.
    capabilities: dict[str, bool] = Field(default_factory=dict)
    checked_at: datetime


class ModelInfo(BaseModel):
    name: str
    display_name: str | None = None
    family: str | None = None
    parameter_size: str | None = None
    size_bytes: int | None = None
    context_length: int | None = None
    # None when unknown (the provider did not say).
    supports_tools: bool | None = None
    is_llama: bool = False


class ModelList(BaseModel):
    provider: ProviderId
    supported: bool
    models: list[ModelInfo]
    message: str | None = None


# Events


class SessionStarted(BaseModel):
    type: Literal["session_started"] = "session_started"
    provider: ProviderId
    model: str | None
    # The provider's own id for this conversation (Codex thread id), if it has one.
    provider_session_id: str | None = None


class TextDelta(BaseModel):
    type: Literal["text_delta"] = "text_delta"
    text: str


class AssistantMessage(BaseModel):
    """A finished assistant message (the deltas before it, joined)."""

    type: Literal["message"] = "message"
    text: str


class ToolCallStarted(BaseModel):
    type: Literal["tool_call_started"] = "tool_call_started"
    call_id: str
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class ToolCallFinished(BaseModel):
    type: Literal["tool_call_finished"] = "tool_call_finished"
    call_id: str
    name: str
    ok: bool
    # A short, readable result or error; full results go to the model, not the UI.
    summary: str
    error_code: str | None = None


class Notice(BaseModel):
    type: Literal["notice"] = "notice"
    level: Literal["info", "warning"] = "info"
    message: str


class ErrorEvent(BaseModel):
    type: Literal["error"] = "error"
    code: AgentErrorCode
    message: str
    retryable: bool = False
    details: dict[str, Any] = Field(default_factory=dict)


class Usage(BaseModel):
    """Tokens as the provider counted them; None when it reported no count."""

    input_tokens: int | None = None
    output_tokens: int | None = None


def add_counts(total: int | None, count: int | None) -> int | None:
    """Add two counts where None is "not reported", which is not zero."""
    return total if count is None else (total or 0) + count


class UsageUpdate(BaseModel):
    """Tokens this turn used so far, for providers that report them before the end."""

    type: Literal["usage"] = "usage"
    usage: Usage


class Done(BaseModel):
    type: Literal["done"] = "done"
    status: Literal["completed", "cancelled", "failed"]
    usage: Usage | None = None
    # ``usage`` counts the whole provider session, earlier turns included.
    usage_is_session_total: bool = False


AgentEvent = Annotated[
    SessionStarted
    | TextDelta
    | AssistantMessage
    | ToolCallStarted
    | ToolCallFinished
    | Notice
    | UsageUpdate
    | ErrorEvent
    | Done,
    Field(discriminator="type"),
]


# Turns and cancellation


class CancelToken:
    """Set from the API thread to stop a running turn. Providers register callbacks that
    interrupt blocking work (kill a subprocess, close an HTTP response)."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._callbacks: list[Callable[[], None]] = []
        self.reason: Literal["user", "timeout"] | None = None

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def cancel(self, reason: Literal["user", "timeout"] = "user") -> None:
        with self._lock:
            if self._event.is_set():
                return
            self.reason = reason
            self._event.set()
            callbacks = list(self._callbacks)
        for callback in callbacks:
            # Interrupting is best effort.
            with contextlib.suppress(Exception):
                callback()

    def on_cancel(self, callback: Callable[[], None]) -> Callable[[], None]:
        """Run ``callback`` on cancel (at once if already cancelled). Returns an
        unregister function."""
        with self._lock:
            if not self._event.is_set():
                self._callbacks.append(callback)

                def unregister() -> None:
                    with self._lock:
                        if callback in self._callbacks:
                            self._callbacks.remove(callback)

                return unregister
        callback()
        return lambda: None

    def wait(self, seconds: float) -> bool:
        return self._event.wait(seconds)


@dataclass(frozen=True)
class HistoryMessage:
    role: Literal["user", "assistant"]
    content: str


@dataclass
class AgentTurn:
    """One user message to answer, with everything a provider needs."""

    project_id: str
    prompt: str
    config: AssistantConfig
    model: str | None = None
    # Earlier messages of this conversation, oldest first (Ollama replays them).
    history: list[HistoryMessage] = field(default_factory=list)
    # The provider's own session id from an earlier turn (Codex resumes it).
    provider_session_id: str | None = None
    conversation_id: str | None = None
    # Built by the context manager. Without them, providers fall back to the core prompt.
    instructions: str | None = None
    # For a model that turns out not to support tools.
    instructions_without_tools: str | None = None
    # Skills, project state, preferences, and summary for this message.
    context: str | None = None
    # The guarded tools of this run (``app.agents.toolbox.Toolbox``). None: no tools.
    toolbox: "Toolbox | None" = None
    # Ollama: context window, how long to keep the model loaded, and a slot to hold while
    # the model runs (never while a tool runs, which needs a slot of its own).
    num_ctx: int | None = None
    keep_alive: str | None = None
    inference_slot: Callable[[], contextlib.AbstractContextManager[None]] = contextlib.nullcontext


@dataclass
class StructuredRequest:
    """One request for a JSON answer that matches ``schema`` (agent planning).

    The orchestrator builds ``system`` and ``prompt`` from compact project context; the
    provider never receives audio. ``read_tools`` lets a provider that runs its own tool
    loop (Codex, through MCP) call read-only studio tools while it plans; it can never
    change the session, because changes only happen in the orchestrator's executor.
    """

    project_id: str
    system: str
    prompt: str
    schema: dict[str, Any]
    schema_name: str
    config: AssistantConfig
    model: str | None = None
    # Local providers: context window to request, and the most tokens to generate.
    num_ctx: int | None = None
    max_output_tokens: int | None = None
    keep_alive: str | None = None
    timeout_seconds: float = 300.0
    read_tools: bool = False
    # Scratch folder name for providers that need one (Codex).
    scratch_id: str | None = None


@dataclass
class StructuredResponse:
    text: str
    model: str | None
    input_tokens: int | None = None
    output_tokens: int | None = None
    duration_seconds: float = 0.0


class ModelCapabilities(BaseModel):
    """What one model can do, discovered from the provider rather than assumed."""

    provider: ProviderId
    model: str | None
    installed: bool
    structured_output: bool
    tools: bool | None = None
    thinking: bool | None = None
    context_length: int | None = None
    size_bytes: int | None = None
    notes: list[str] = Field(default_factory=list)


class AgentProvider(ABC):
    """An assistant backend. Implementations must be safe to call from several threads."""

    info: ProviderInfo

    def model_capabilities(self, config: AssistantConfig, model: str | None) -> ModelCapabilities:
        """Discover what ``model`` supports. Raises ``AgentError`` if the provider is
        unavailable. Providers without structured output keep this default."""
        return ModelCapabilities(
            provider=self.info.id, model=model, installed=True, structured_output=False
        )

    def generate_structured(
        self, request: StructuredRequest, cancel: CancelToken
    ) -> StructuredResponse:
        """Answer with JSON text that should match ``request.schema``. The caller parses
        and validates it. Raises ``AgentError`` (``cancelled`` when cancelled)."""
        raise AgentError("unsupported_version", f"{self.info.name} cannot produce structured plans")

    def unload_model(self, config: AssistantConfig, model: str) -> bool:
        """Free the memory a local model holds. Returns True if something was unloaded."""
        return False

    @property
    def id(self) -> ProviderId:
        return self.info.id

    @abstractmethod
    def check_availability(self, config: AssistantConfig) -> Availability:
        """Detect the provider on this machine. Never raises."""

    @abstractmethod
    def list_models(self, config: AssistantConfig) -> ModelList:
        """Models the user can choose. Raises ``AgentError`` if the provider is unavailable."""

    @abstractmethod
    def run_turn(self, turn: AgentTurn, cancel: CancelToken) -> Iterator[AgentEvent]:
        """Answer one message. Yields events and ends with exactly one ``Done``.

        Expected failures are yielded as ``ErrorEvent`` followed by ``Done(failed)``;
        cancellation ends with ``Done(cancelled)``. Implementations may raise
        ``AgentError`` before the first event for problems found up front.
        """
