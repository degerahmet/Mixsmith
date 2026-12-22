"""Typed records of agent orchestration: classification, routing, plans, results, events.

These models are stored as JSON on ``AgentExecution`` rows and returned by the API, so
they are the contract between the orchestrator, the database, and the frontend
(``frontend/src/api/agent.ts`` mirrors them).

A *plan draft* is what a model writes; a *processing plan* is the draft after the
orchestrator added identifiers, revision, policy, and limits. Only processing plans are
validated and executed.
"""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.config import AIProviderMode, ApprovalMode


def utc_now() -> datetime:
    return datetime.now(UTC)


class ExecutionState(StrEnum):
    PENDING = "pending"
    ANALYZING = "analyzing"
    CLASSIFYING = "classifying"
    ROUTING = "routing"
    PLANNING = "planning"
    VALIDATING = "validating"
    AWAITING_APPROVAL = "awaiting_approval"
    EXECUTING = "executing"
    EVALUATING = "evaluating"
    REFINING = "refining"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


TERMINAL_STATES = frozenset(
    {ExecutionState.COMPLETED, ExecutionState.FAILED, ExecutionState.CANCELLED}
)
# States in which no worker is running the execution.
RESTING_STATES = TERMINAL_STATES | {ExecutionState.AWAITING_APPROVAL}

ExecutionProvider = Literal["deterministic", "local", "advanced"]
Complexity = Literal["trivial", "simple", "moderate", "complex"]
TaskCategory = Literal["analysis", "explanation", "mixing", "mastering", "export", "preview"]
Priority = Literal["high", "normal", "low"]
Outcome = Literal["success", "issues", "not_applied", "partial"]


# Classification and routing


class TaskClassification(BaseModel):
    category: TaskCategory
    complexity: Complexity
    # A short machine name such as "measure_loudness" or "set_track_gain".
    intent: str
    # Safe to run as a fixed plan without asking a model.
    deterministic: bool
    needs_mutation: bool
    affected_track_ids: list[int] = Field(default_factory=list)
    required_analysis: list[str] = Field(default_factory=list)
    score: float = 0.0
    reasons: list[str] = Field(default_factory=list)
    features: dict[str, Any] = Field(default_factory=dict)
    # Set when the request asks for something Mixsmith cannot do (MP3 export, ...).
    unsupported: str | None = None
    source: Literal["rules", "rules+local_model"] = "rules"


class RoutingDecision(BaseModel):
    provider: ExecutionProvider
    model: str | None = None
    mode: AIProviderMode
    kind: Literal["initial", "escalation"] = "initial"
    escalated_from: ExecutionProvider | None = None
    reason: str
    warnings: list[str] = Field(default_factory=list)
    # What the router looked at: availability, consent, memory, capabilities.
    considered: dict[str, Any] = Field(default_factory=dict)
    decided_at: datetime = Field(default_factory=utc_now)


# Plans


StepId = str


class PlanStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: StepId = Field(min_length=1, max_length=40, pattern=r"^[A-Za-z0-9_.-]+$")
    tool: str = Field(min_length=1, max_length=64)
    arguments: dict[str, Any] = Field(default_factory=dict)
    depends_on: list[StepId] = Field(default_factory=list, max_length=20)
    purpose: str | None = Field(default=None, max_length=300)


class ExpectedOutcome(BaseModel):
    """Technical targets the plan aims for; checked by the quality evaluation."""

    model_config = ConfigDict(extra="forbid")

    target_lufs: float | None = Field(default=None, ge=-40.0, le=-3.0)
    lufs_tolerance_lu: float = Field(default=1.0, ge=0.1, le=6.0)
    max_true_peak_dbtp: float | None = Field(default=None, ge=-12.0, le=0.0)
    # Largest loudness change the plan expects; larger changes are flagged.
    max_loudness_change_lu: float | None = Field(default=None, ge=0.0, le=24.0)
    notes: str | None = Field(default=None, max_length=300)


class ValidationRequirements(BaseModel):
    prevent_clipping: bool = True
    true_peak_ceiling_dbtp: float = -1.0
    preserve_stereo_integrity: bool = True
    # Crest factor may drop at most this much (excessive compression or limiting).
    max_crest_factor_drop_db: float = 3.0
    # Loudness may change at most this much unless the plan expects more.
    max_unexpected_loudness_change_lu: float = 3.0
    # Render a preview after the changes and compare it with the measurements before.
    evaluate: bool = True


class ApprovalRequirements(BaseModel):
    required: bool = False
    reason: str | None = None
    approval_mode: ApprovalMode = "automatic_preview"
    session_changing_steps: list[StepId] = Field(default_factory=list)
    steps_needing_approval: list[StepId] = Field(default_factory=list)


class ExecutionConstraints(BaseModel):
    max_steps: int
    max_tool_calls: int
    timeout_seconds: float
    allowed_tools: list[str]
    analysis_window_seconds: float


class AnalysisSummary(BaseModel):
    """Compact measurements of one thing: the mix, a track, or masking."""

    scope: str  # "mix", "track:<id>", "masking"
    label: str
    metrics: dict[str, Any] = Field(default_factory=dict)
    issues: list[str] = Field(default_factory=list)


class PlanDraft(BaseModel):
    """What a model returns. Arguments are checked later, against the tool registry."""

    model_config = ConfigDict(extra="ignore")

    objective: str = Field(min_length=1, max_length=300)
    # Plain-language explanation for the user (the answer, for explanation requests).
    summary: str = Field(default="", max_length=2000)
    steps: list[PlanStep] = Field(default_factory=list, max_length=100)
    expected: ExpectedOutcome | None = None


class ProcessingPlan(BaseModel):
    id: str
    project_id: str
    session_id: int
    expected_revision: int
    request: str
    provider: ExecutionProvider
    model: str | None = None
    classification: TaskClassification
    objective: str
    summary: str = ""
    analysis: list[AnalysisSummary] = Field(default_factory=list)
    steps: list[PlanStep]
    expected: ExpectedOutcome = Field(default_factory=ExpectedOutcome)
    validation: ValidationRequirements = Field(default_factory=ValidationRequirements)
    approval: ApprovalRequirements = Field(default_factory=ApprovalRequirements)
    constraints: ExecutionConstraints
    attempt: int = 1
    # The plan this one refines, if any.
    refines: str | None = None
    created_at: datetime = Field(default_factory=utc_now)


# Validation


class ValidationIssue(BaseModel):
    code: str
    message: str
    step_id: StepId | None = None
    field: str | None = None
    # "error" blocks the plan; "policy" means the plan is valid but may not run under the
    # current approval mode (it is kept as a proposal).
    severity: Literal["error", "policy"] = "error"


class ValidationReport(BaseModel):
    valid: bool
    issues: list[ValidationIssue] = Field(default_factory=list)
    checked_revision: int | None = None
    # Step ids in the order they will run.
    order: list[StepId] = Field(default_factory=list)
    checked_at: datetime = Field(default_factory=utc_now)

    @property
    def errors(self) -> list[ValidationIssue]:
        return [i for i in self.issues if i.severity == "error"]

    @property
    def policy_issues(self) -> list[ValidationIssue]:
        return [i for i in self.issues if i.severity == "policy"]


# Execution results


StepStatus = Literal["completed", "failed", "skipped", "cancelled"]


class StepError(BaseModel):
    code: str
    message: str


class StepResult(BaseModel):
    step_id: StepId
    tool: str
    status: StepStatus
    arguments: dict[str, Any] = Field(default_factory=dict)
    changes_session: bool = False
    revision_before: int | None = None
    revision_after: int | None = None
    summary: str = ""
    # A compact copy of the tool's result (measurements, the changed setting).
    result: dict[str, Any] | None = None
    error: StepError | None = None
    cached: bool = False
    started_at: datetime | None = None
    duration_ms: float | None = None


class EvaluationCheck(BaseModel):
    name: str
    passed: bool
    message: str
    measured: float | None = None
    limit: float | None = None


class EvaluationReport(BaseModel):
    passed: bool
    checks: list[EvaluationCheck] = Field(default_factory=list)
    before: dict[str, Any] = Field(default_factory=dict)
    after: dict[str, Any] = Field(default_factory=dict)
    regressions: list[str] = Field(default_factory=list)
    recommend_refinement: bool = False
    note: str = (
        "Technical measurements only. They show whether targets were met and nothing "
        "regressed, not whether the result sounds better: listen before you keep it."
    )


class ExecutionResult(BaseModel):
    outcome: Outcome
    # Deterministic, measurement-based summary written by Mixsmith.
    summary: str
    # The model's own explanation of its plan, when a model planned.
    model_summary: str | None = None
    applied: bool = False
    warnings: list[str] = Field(default_factory=list)
    # A complex task ran on the local model because cloud escalation was not allowed.
    degraded: bool = False
    preview_render_id: str | None = None
    reverted_at: datetime | None = None


class ExecutionError(BaseModel):
    code: str
    message: str
    retryable: bool = False
    details: dict[str, Any] = Field(default_factory=dict)


# Events


EventType = Literal[
    "agent.started",
    "agent.queued",
    "agent.state.changed",
    "agent.analysis.started",
    "agent.analysis.completed",
    "agent.task.classified",
    "agent.provider.selected",
    "agent.provider.escalated",
    "agent.provider.retry",
    "agent.plan.created",
    "agent.plan.validated",
    "agent.plan.rejected",
    "agent.approval.required",
    "agent.approval.granted",
    "agent.tool.started",
    "agent.tool.completed",
    "agent.tool.failed",
    "agent.render.started",
    "agent.render.completed",
    "agent.evaluation.completed",
    "agent.refinement.started",
    "agent.resources.waiting",
    "agent.reverted",
    "agent.completed",
    "agent.failed",
    "agent.cancelled",
]


class ExecutionEvent(BaseModel):
    seq: int
    type: EventType
    execution_id: str
    project_id: str
    state: ExecutionState
    message: str
    provider: ExecutionProvider | None = None
    model: str | None = None
    tool: str | None = None
    duration_ms: float | None = None
    progress: float | None = None
    data: dict[str, Any] = Field(default_factory=dict)
    timestamp: datetime
