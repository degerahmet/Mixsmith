"""Request and response models of the agent orchestration API (``/api/agent``,
``/api/projects/{id}/agent/executions``). Mirrored in ``frontend/src/api/agent.ts``."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.agents.base import ModelCapabilities
from app.agents.config import AgentConfig
from app.agents.schemas import (
    AnalysisSummary,
    EvaluationReport,
    ExecutionError,
    ExecutionEvent,
    ExecutionProvider,
    ExecutionResult,
    ExecutionState,
    Priority,
    ProcessingPlan,
    RoutingDecision,
    StepResult,
    TaskClassification,
    ValidationReport,
)
from app.core.config import AIProviderMode, ApprovalMode, HardwareProfileName

MAX_REQUEST_CHARS = 4000


class AgentExecutionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    request: str = Field(min_length=1, max_length=MAX_REQUEST_CHARS)
    # Omit for the project's first session ("Main mix").
    session_id: int | None = Field(default=None, ge=1)
    # Omit to use the configured defaults.
    mode: AIProviderMode | None = None
    approval_mode: ApprovalMode | None = None
    priority: Priority = "normal"


class ApproveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The plan you reviewed; refused if the execution has moved on to another plan.
    plan_id: str = Field(min_length=1, max_length=64)


class RejectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    reason: str | None = Field(default=None, max_length=500)


class ExecutionCounters(BaseModel):
    iterations: int
    refinements: int
    tool_calls: int
    provider_calls: int
    escalations: int


class AgentExecutionSummary(BaseModel):
    id: str
    project_id: str
    session_id: int | None
    request: str
    mode: AIProviderMode
    approval_mode: ApprovalMode
    priority: Priority
    state: ExecutionState
    provider: ExecutionProvider | None
    model: str | None
    outcome: str | None
    summary: str | None
    created_at: datetime
    finished_at: datetime | None
    duration_ms: float | None


class AgentExecutionRead(AgentExecutionSummary):
    classification: TaskClassification | None
    routing: list[RoutingDecision]
    analysis: list[AnalysisSummary]
    plan: ProcessingPlan | None
    plan_count: int
    validation: ValidationReport | None
    validation_failures: list[ValidationReport]
    steps: list[StepResult]
    evaluation: EvaluationReport | None
    result: ExecutionResult | None
    error: ExecutionError | None
    counters: ExecutionCounters
    base_revision: int | None
    output_revision: int | None
    # The session can be put back to how it was before this execution changed it.
    revertible: bool
    queue_position: int | None
    started_at: datetime | None
    updated_at: datetime


class AgentExecutionList(BaseModel):
    items: list[AgentExecutionSummary]
    total: int
    offset: int
    limit: int


class PlanRead(BaseModel):
    execution_id: str
    state: ExecutionState
    plan: ProcessingPlan | None
    plans: list[ProcessingPlan]
    validation: ValidationReport | None


class RoutingRead(BaseModel):
    execution_id: str
    classification: TaskClassification | None
    decisions: list[RoutingDecision]


class EventList(BaseModel):
    execution_id: str
    state: ExecutionState
    events: list[ExecutionEvent]
    # Pass as ``after`` to get only newer events.
    last_seq: int


class ProviderRoleStatus(BaseModel):
    role: Literal["local", "advanced"]
    provider: Literal["ollama", "codex"]
    inference: Literal["local", "cloud"]
    enabled: bool
    available: bool
    model: str | None
    message: str | None
    capabilities: ModelCapabilities | None = None
    # Advanced only: whether auto mode may escalate to it.
    may_escalate: bool | None = None


class EffectiveAgentConfig(BaseModel):
    mode: AIProviderMode
    approval_mode: ApprovalMode
    hardware_profile: HardwareProfileName
    allow_cloud_escalation: bool
    cloud_consent: bool
    codex_enabled: bool
    local_model: str
    keep_alive: str
    limits: dict[str, Any]
    profile: dict[str, Any]
    # The saved runtime overrides (null = startup default).
    overrides: AgentConfig


class AgentStatus(BaseModel):
    config: EffectiveAgentConfig
    providers: list[ProviderRoleStatus]
    resources: dict[str, Any]
    queue: dict[str, Any]
