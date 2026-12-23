"""The agent orchestrator: one supervisor that turns a request into checked, executed,
measured changes, whichever provider (or none) does the planning.

    request → context → analysis → classification → routing → plan → validation
            → approval (if required) → execution → preview render → evaluation
            → done, or a bounded refinement

The ``AgentOrchestrator`` is the public face (start, approve, reject, cancel, revert,
status); ``_Supervisor`` runs one execution on a scheduler thread and owns its state
machine. Providers only ever write plans: every change goes through ``PlanValidator``
and ``PlanExecutor`` here, so Ollama and Codex are held to the same validation, scope,
revision, approval, and resource rules. Nothing about a specific model lives in this
module; a new provider needs an ``AgentProvider`` with ``generate_structured``.

Limits (iterations, refinements, tool calls, steps, provider retries, time, context)
come from ``AgentPolicy`` and are enforced here and in the executor. Every decision is
recorded on the execution row and as an event.
"""

import contextlib
import json
import logging
import os
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from typing import Any, cast

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.agents import providers, repository
from app.agents.base import AgentError, CancelToken, StructuredRequest
from app.agents.classifier import CLASSIFY_SCHEMA, CLASSIFY_SYSTEM, Classified, classify
from app.agents.config import AssistantConfig, load_config
from app.agents.context import (
    ContextBudgetExceededError,
    ContextRequest,
    SessionFacts,
    load_facts,
)
from app.agents.events import EventRecorder
from app.agents.executor import (
    ExecutionCancelledError,
    ExecutionLimitError,
    PlanExecutor,
    RunContext,
)
from app.agents.planner import BASE_RULES, Planner, PlanParseError
from app.agents.policies import AgentPolicy, effective_policy, with_overrides
from app.agents.resources import ResourceLimits, ResourceManager, ResourceUnavailableError
from app.agents.roles import AnalysisRole, EvaluationRole, PlanningRole, planning_role
from app.agents.router import ProviderState, Router, RoutingError, cloud_permitted
from app.agents.scheduler import ExecutionScheduler
from app.agents.schemas import (
    TERMINAL_STATES,
    AnalysisSummary,
    EvaluationReport,
    EventType,
    ExecutionConstraints,
    ExecutionError,
    ExecutionProvider,
    ExecutionResult,
    ExecutionState,
    ExpectedOutcome,
    Outcome,
    PlanDraft,
    Priority,
    ProcessingPlan,
    RoutingDecision,
    StepResult,
    TaskClassification,
    ValidationRequirements,
    utc_now,
)
from app.agents.state_machine import check_transition
from app.agents.validator import PlanValidator, PreparedPlan, operation_signature
from app.core.config import AIProviderMode, ApprovalMode
from app.db.types import utcnow
from app.models import AgentExecution, AudioSession, Project
from app.schemas.agent import AgentExecutionCreate
from app.schemas.project import ProjectSettings
from app.services import history
from app.services import sessions as session_service
from app.services import tracks as track_service
from app.tools.registry import ToolRegistry

logger = logging.getLogger(__name__)

S = ExecutionState
PROVIDER_IDS: dict[ExecutionProvider, str] = {"local": "ollama", "advanced": "codex"}
TIMEOUT_MESSAGE = "The execution reached its time limit (AGENT_TIMEOUT_SECONDS)"


class OrchestratorError(Exception):
    """A request the orchestrator refuses (maps to an HTTP error in the API)."""

    def __init__(self, status: int, message: str, code: str | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code


class _Stop(Exception):  # noqa: N818 - control flow, not an error
    """Ends the supervisor loop in a final state."""

    def __init__(
        self,
        state: ExecutionState,
        *,
        error: ExecutionError | None = None,
        result: ExecutionResult | None = None,
    ) -> None:
        super().__init__(state.value)
        self.state = state
        self.error = error
        self.result = result


class _Pause(Exception):  # noqa: N818 - control flow, not an error
    """The execution waits (for approval); no worker holds it."""


def _fail(code: str, message: str, *, retryable: bool = False, **details: Any) -> _Stop:
    return _Stop(
        S.FAILED,
        error=ExecutionError(code=code, message=message, retryable=retryable, details=details),
    )


class AgentOrchestrator:
    def __init__(
        self,
        *,
        registry: ToolRegistry | None = None,
        session_factory: Callable[[], Session] | None = None,
        resources: ResourceManager | None = None,
        scheduler: ExecutionScheduler | None = None,
        config_loader: Callable[[], AssistantConfig] = load_config,
    ) -> None:
        if registry is None:
            from app.tools.studio import REGISTRY

            registry = REGISTRY
        if session_factory is None:
            from app.db.session import SessionLocal

            session_factory = SessionLocal
        self.registry = registry
        self.session_factory = session_factory
        self.resources = resources or ResourceManager()
        self.scheduler = scheduler or ExecutionScheduler(workers=1)
        self.config_loader = config_loader
        self.events = EventRecorder(session_factory)
        self.executor = PlanExecutor(registry, session_factory, self.resources)
        self.validator = PlanValidator(registry)
        self.planner = Planner(self.resources)
        self.router = Router()
        self.analysis = AnalysisRole()
        self.evaluation = EvaluationRole()
        # Executions handed to the scheduler right now (between the commit and submit),
        # so a status read in between does not mistake them for interrupted ones.
        self._handing_over: set[str] = set()
        self._handover_lock = threading.Lock()

    def _is_active(self, execution_id: str) -> bool:
        with self._handover_lock:
            if execution_id in self._handing_over:
                return True
        return self.scheduler.is_active(execution_id)

    @contextlib.contextmanager
    def _handover(self, execution_id: str) -> Iterator[None]:
        with self._handover_lock:
            self._handing_over.add(execution_id)
        try:
            yield
        finally:
            with self._handover_lock:
                self._handing_over.discard(execution_id)

    # Policy and resources

    def policy(
        self,
        project_settings: ProjectSettings | None = None,
        *,
        mode: str | None = None,
        approval_mode: str | None = None,
    ) -> AgentPolicy:
        config = self.config_loader()
        model = project_settings.ollama_model if project_settings else None
        base = effective_policy(config, model)
        return with_overrides(
            base,
            mode=cast(AIProviderMode | None, mode),
            approval_mode=cast(ApprovalMode | None, approval_mode),
        )

    def apply_profile(self, policy: AgentPolicy) -> None:
        self.resources.configure(
            ResourceLimits(
                max_local_inference_jobs=policy.max_local_inference_jobs,
                max_audio_processing_jobs=policy.max_audio_processing_jobs,
                exclusive_heavy_stages=policy.profile.exclusive_heavy_stages,
                memory_reserve_mb=policy.profile.memory_reserve_mb,
            )
        )
        self.scheduler.resize(policy.profile.max_concurrent_executions)

    # Provider checks (shared by the router, the status endpoint, and planning)

    def local_state(self, policy: AgentPolicy, config: AssistantConfig) -> ProviderState:
        provider = providers.get_provider("ollama")
        status = providers.availability(provider, config)
        if not status.available:
            return ProviderState(
                False, policy.local_model, status.message or "Ollama is not running"
            )
        try:
            caps = provider.model_capabilities(config, policy.local_model)
        except AgentError as exc:
            return ProviderState(False, policy.local_model, exc.message)
        if not caps.installed:
            return ProviderState(
                False,
                policy.local_model,
                f"the model {policy.local_model} is not installed (ollama pull "
                f"{policy.local_model})",
                caps,
            )
        return ProviderState(True, policy.local_model, None, caps)

    def advanced_state(self, policy: AgentPolicy, config: AssistantConfig) -> ProviderState:
        if not policy.codex_enabled:
            return ProviderState(False, None, "Codex CLI is disabled (CODEX_CLI_ENABLED)")
        provider = providers.get_provider("codex")
        status = providers.availability(provider, config)
        if not status.available:
            return ProviderState(False, config.codex.model, status.message or "Codex unavailable")
        return ProviderState(True, config.codex.model, None)

    # API-facing operations

    def start(self, db: Session, project: Project, body: AgentExecutionCreate) -> AgentExecution:
        settings = ProjectSettings.model_validate(project.settings or {})
        try:
            facts = load_facts(db, project.id, body.session_id)
        except LookupError as exc:
            raise OrchestratorError(404, str(exc)) from exc
        policy = self.policy(settings, mode=body.mode, approval_mode=body.approval_mode)
        row = AgentExecution(
            project_id=project.id,
            session_id=facts.session_id,
            request=body.request,
            mode=policy.mode,
            approval_mode=policy.approval_mode,
            priority=body.priority,
            state=S.PENDING.value,
            base_revision=facts.revision,
            routing=[],
            analysis=[],
            plans=[],
            validation_failures=[],
            steps=[],
        )
        db.add(row)
        db.flush()
        with self._handover(row.id):
            db.commit()
            db.refresh(row)
            self.events.emit(
                row.id,
                project.id,
                "agent.queued",
                S.PENDING,
                f"Queued ({body.priority} priority): {body.request[:120]}",
                data={"mode": policy.mode, "approval_mode": policy.approval_mode},
            )
            self.apply_profile(policy)
            execution_id = row.id
            self.scheduler.submit(
                execution_id, lambda token: self._work(execution_id, token), body.priority
            )
        return row

    def refresh(self, db: Session, row: AgentExecution) -> AgentExecution:
        """Mark the execution interrupted if its worker is gone (after a restart)."""
        if repository.worker_gone(row, self._is_active):
            # It may have ended after the row was read, so look at the row once more.
            db.refresh(row)
            if not repository.worker_gone(row, self._is_active):
                return row
            row = repository.mark_interrupted(db, row)
            self.events.emit(
                row.id,
                row.project_id,
                "agent.failed",
                S.FAILED,
                str((row.error or {}).get("message")),
            )
        return row

    def approve(
        self, db: Session, project: Project, execution_id: str, plan_id: str
    ) -> AgentExecution:
        row = self._row(db, project, execution_id)
        if row.state != S.AWAITING_APPROVAL.value:
            raise OrchestratorError(409, f"The execution is {row.state}, not awaiting approval")
        if not row.plan or row.plan.get("id") != plan_id:
            raise OrchestratorError(409, "That plan is no longer the execution's current plan")
        execution_id = row.id
        with self._handover(execution_id):
            # Claim the approval atomically: a second approve (or a cancel) in between loses.
            claimed = db.execute(
                update(AgentExecution)
                .where(
                    AgentExecution.id == execution_id,
                    AgentExecution.state == S.AWAITING_APPROVAL.value,
                )
                .values(state=S.VALIDATING.value, updated_at=utcnow())
            )
            db.commit()
            if getattr(claimed, "rowcount", 0) != 1:
                raise OrchestratorError(409, "The execution is no longer awaiting approval")
            self.events.emit(
                execution_id,
                project.id,
                "agent.approval.granted",
                S.AWAITING_APPROVAL,
                "Plan approved",
            )
            self.events.emit(
                execution_id,
                project.id,
                "agent.state.changed",
                S.VALIDATING,
                "Plan approved: checking it again against the session",
                data={"from": S.AWAITING_APPROVAL.value, "to": S.VALIDATING.value},
            )
            self.scheduler.submit(
                execution_id,
                lambda token: self._work(execution_id, token, approved_plan=plan_id),
                cast(Priority, row.priority),
            )
        db.refresh(row)
        return row

    def reject(
        self, db: Session, project: Project, execution_id: str, reason: str | None
    ) -> AgentExecution:
        row = self._row(db, project, execution_id)
        if row.state != S.AWAITING_APPROVAL.value:
            raise OrchestratorError(409, f"The execution is {row.state}, not awaiting approval")
        result = ExecutionResult(
            outcome="not_applied",
            summary="You rejected the plan; nothing was changed."
            + (f" Reason: {reason}" if reason else ""),
        )
        return self._finish_resting(db, row, S.CANCELLED, result, "agent.cancelled")

    def cancel(self, db: Session, project: Project, execution_id: str) -> AgentExecution:
        row = self._row(db, project, execution_id)
        state = S(row.state)
        if state in TERMINAL_STATES:
            raise OrchestratorError(409, f"The execution already ended ({row.state})")
        if state == S.AWAITING_APPROVAL:
            result = ExecutionResult(outcome="not_applied", summary="Cancelled before approval.")
            return self._finish_resting(db, row, S.CANCELLED, result, "agent.cancelled")
        outcome = self.scheduler.cancel(row.id)
        if outcome == "dequeued" or (
            outcome == "unknown" and repository.worker_gone(row, self._is_active)
        ):
            result = ExecutionResult(outcome="not_applied", summary="Cancelled before it started.")
            return self._finish_resting(db, row, S.CANCELLED, result, "agent.cancelled")
        row.cancel_requested = True
        db.commit()
        db.refresh(row)
        return row

    def revert(self, db: Session, project: Project, execution_id: str) -> AgentExecution:
        row = self._row(db, project, execution_id)
        if S(row.state) not in TERMINAL_STATES:
            raise OrchestratorError(409, "Wait for the execution to end before reverting it")
        if not row.snapshot:
            raise OrchestratorError(409, "This execution did not change the session")
        if row.result and row.result.get("reverted_at"):
            raise OrchestratorError(409, "This execution was already reverted")
        session = db.get(AudioSession, row.session_id) if row.session_id else None
        if session is None:
            raise OrchestratorError(409, "The session no longer exists")
        db.refresh(session)
        if session.revision != row.output_revision:
            raise OrchestratorError(
                409,
                f"The session changed after this execution (revision {session.revision}, the "
                f"execution left it at {row.output_revision}). Reverting would undo later edits.",
                code="conflict",
            )
        try:
            before = history.at_revision(db, session.id, int(row.snapshot.get("revision") or 0))
            with history.source(
                kind="restore",
                parent_id=before.id if before else None,
                summary="Reverted the assistant's changes",
            ):
                revision = track_service.restore_mix_settings(
                    db, project, session, row.snapshot, expected_revision=session.revision
                )
        except session_service.RevisionConflictError as exc:
            raise OrchestratorError(409, str(exc), code="conflict") from exc
        result = ExecutionResult.model_validate(row.result or {"outcome": "success", "summary": ""})
        result.reverted_at = utc_now()
        row.result = result.model_dump(mode="json")
        row.output_revision = revision
        db.commit()
        db.refresh(row)
        self.events.emit(
            row.id,
            project.id,
            "agent.reverted",
            S(row.state),
            f"Reverted: the session's mixer settings are back to revision "
            f"{row.snapshot.get('revision')} (now revision {revision})",
            data={"revision": revision},
        )
        return row

    def queue_position(self, execution_id: str) -> int | None:
        return self.scheduler.queue_position(execution_id)

    def recover(self) -> int:
        return repository.recover_interrupted(self.session_factory, self._is_active)

    def shutdown(self) -> None:
        self.scheduler.shutdown()

    def _row(self, db: Session, project: Project, execution_id: str) -> AgentExecution:
        row = repository.get(db, project.id, execution_id)
        if row is None:
            raise OrchestratorError(404, "Execution not found")
        return self.refresh(db, row)

    def _finish_resting(
        self,
        db: Session,
        row: AgentExecution,
        state: ExecutionState,
        result: ExecutionResult,
        event: EventType,
    ) -> AgentExecution:
        current = S(row.state)
        check_transition(current, state)
        # Conditional on the state that was read, so it never overwrites a worker that
        # took the execution over in between (an approval, for example).
        changed = db.execute(
            update(AgentExecution)
            .where(AgentExecution.id == row.id, AgentExecution.state == current.value)
            .values(
                state=state.value,
                result=result.model_dump(mode="json"),
                finished_at=utcnow(),
                updated_at=utcnow(),
            )
        )
        db.commit()
        db.refresh(row)
        if getattr(changed, "rowcount", 0) != 1:
            raise OrchestratorError(409, f"The execution moved on meanwhile ({row.state})")
        self.events.emit(row.id, row.project_id, event, state, result.summary)
        return row

    # The worker

    def _work(
        self, execution_id: str, token: CancelToken, approved_plan: str | None = None
    ) -> None:
        supervisor = _Supervisor(self, execution_id, token, approved_plan)
        supervisor.run()


class _Supervisor:
    """Runs one execution: the state machine, limits, routing, and roles."""

    def __init__(
        self,
        orch: AgentOrchestrator,
        execution_id: str,
        token: CancelToken,
        approved_plan: str | None,
    ) -> None:
        self.o = orch
        self.id = execution_id
        self.token = token
        self.approved_plan = approved_plan
        row = repository.load(orch.session_factory, execution_id)
        self.row = row
        self.project_id = row.project_id
        self.session_id = row.session_id
        self.state = S(row.state)
        self.config = orch.config_loader()
        with orch.session_factory() as db:
            project = db.get(Project, row.project_id)
            settings = ProjectSettings.model_validate(project.settings or {}) if project else None
        self.settings = settings or ProjectSettings()
        self.policy = orch.policy(self.settings, mode=row.mode, approval_mode=row.approval_mode)
        self.limits = self.policy.limits
        self.started = time.monotonic()
        self.deadline = self.started + self.limits.timeout_seconds
        self.routing = [RoutingDecision.model_validate(r) for r in row.routing or []]
        self.plans = list(row.plans or [])
        self.steps = [StepResult.model_validate(s) for s in row.steps or []]
        self.validation_failures = list(row.validation_failures or [])
        self.analysis = [AnalysisSummary.model_validate(a) for a in row.analysis or []]
        self.classification = (
            TaskClassification.model_validate(row.classification) if row.classification else None
        )
        self.classified: Classified | None = None
        self.counters = {
            "iterations": row.iterations,
            "refinements": row.refinements,
            "tool_calls": row.tool_calls,
            "provider_calls": row.provider_calls,
            "escalations": row.escalations,
        }
        self.feedback: list[str] = []
        self.warnings: list[str] = []
        self.degraded = any(r.warnings for r in self.routing if r.provider == "local")
        self.preview_render_id: str | None = None
        self.evaluation: EvaluationReport | None = None
        self.snapshot_taken = row.snapshot is not None
        self.ctx: RunContext | None = None
        self._states: dict[str, Any] = {}
        self.last_planning: dict[str, Any] = {}

    # Bookkeeping

    @property
    def decision(self) -> RoutingDecision | None:
        return self.routing[-1] if self.routing else None

    def emit(self, type: EventType, message: str, **kwargs: Any) -> None:
        decision = self.decision
        kwargs.setdefault("provider", decision.provider if decision else None)
        kwargs.setdefault("model", decision.model if decision else None)
        self.o.events.emit(self.id, self.project_id, type, self.state, message, **kwargs)

    def save(self, **values: Any) -> None:
        self.row = repository.update(self.o.session_factory, self.id, **values)

    def to(self, target: ExecutionState, message: str | None = None) -> None:
        check_transition(self.state, target)
        previous = self.state
        self.state = target
        self.save(state=target.value)
        self.emit(
            "agent.state.changed",
            message or f"{previous.value} → {target.value}",
            data={"from": previous.value, "to": target.value},
        )

    def save_counters(self) -> None:
        if self.ctx is not None:
            self.counters["tool_calls"] = self.ctx.tool_calls
        self.save(**self.counters)

    def save_steps(self) -> None:
        self.save(
            steps=[s.model_dump(mode="json") for s in self.steps],
            output_revision=self.ctx.revision if self.ctx else self.row.output_revision,
        )

    def check(self) -> None:
        if self.token.cancelled:
            if self.token.reason == "timeout":
                raise _fail("timeout", TIMEOUT_MESSAGE)
            raise _Stop(S.CANCELLED)
        if time.monotonic() >= self.deadline:
            raise _fail("timeout", TIMEOUT_MESSAGE)

    def facts(self) -> SessionFacts:
        with self.o.session_factory() as db:
            try:
                return load_facts(db, self.project_id, self.session_id)
            except LookupError as exc:
                raise _fail("not_found", str(exc)) from exc

    def run_context(self, revision: int) -> RunContext:
        if self.ctx is None:
            self.ctx = RunContext(
                execution_id=self.id,
                project_id=self.project_id,
                session_id=self.session_id or 0,
                token=self.token,
                deadline=self.deadline,
                max_tool_calls=self.limits.max_tool_calls,
                revision=revision,
                emit=lambda type, message, **kw: self.emit(type, message, **kw),
                tool_calls=self.counters["tool_calls"],
                before_first_change=self.take_snapshot,
            )
            for step in self.steps:
                if step.changes_session and step.error is not None:
                    self.ctx.failed_operations.add(operation_signature(step.tool, step.arguments))
        else:
            self.ctx.revision = revision
        return self.ctx

    def take_snapshot(self) -> None:
        if self.snapshot_taken:
            return
        with self.o.session_factory() as db:
            session = db.get(AudioSession, self.session_id)
            if session is None:
                return
            db.refresh(session)
            snapshot = track_service.capture_mix_settings(session)
        self.save(snapshot=snapshot)
        self.snapshot_taken = True

    # Main loop

    def run(self) -> None:
        timer = threading.Timer(
            max(0.0, self.deadline - time.monotonic()), lambda: self.token.cancel("timeout")
        )
        timer.daemon = True
        timer.start()
        if self.row.cancel_requested:
            self.token.cancel("user")
        self.save(worker_pid=os.getpid(), started_at=self.row.started_at or utcnow())
        try:
            try:
                if self.approved_plan is not None:
                    self.resume_after_approval()
                else:
                    self.begin()
            except _Pause:
                return
            except _Stop:
                raise
            except ExecutionCancelledError as exc:
                if self.token.reason == "timeout":
                    raise _fail("timeout", "The execution reached its time limit") from exc
                raise _Stop(S.CANCELLED) from exc
            except ExecutionLimitError as exc:
                raise _fail(exc.code, exc.message) from exc
            except ResourceUnavailableError as exc:
                if exc.code == "cancelled":
                    raise _Stop(S.CANCELLED) from exc
                raise _fail(exc.code, exc.message, retryable=True) from exc
            except RoutingError as exc:
                raise _fail(exc.code, exc.message, considered=exc.considered) from exc
            except Exception as exc:
                logger.exception("Agent execution %s failed", self.id)
                raise _fail("internal_error", "The execution failed unexpectedly") from exc
        except _Stop as stop:
            self.finish(stop)
        finally:
            timer.cancel()

    def finish(self, stop: _Stop) -> None:
        state = stop.state
        if state == S.CANCELLED and self.token.reason == "timeout":
            state = S.FAILED
            stop = _fail("timeout", "The execution reached its time limit")
        if self.state in TERMINAL_STATES:
            return
        check_transition(self.state, state)
        result = stop.result
        if result is None and state == S.CANCELLED:
            changed = any(s.changes_session and s.status == "completed" for s in self.steps)
            result = ExecutionResult(
                outcome="partial" if changed else "not_applied",
                summary="Cancelled."
                + (" Changes made before the cancel stay; revert to undo them." if changed else ""),
                applied=changed,
                warnings=self.warnings,
            )
        if result is None and state == S.FAILED:
            changed = any(s.changes_session and s.status == "completed" for s in self.steps)
            if changed:
                result = ExecutionResult(
                    outcome="partial",
                    summary="Failed after changing the session; revert to undo the changes.",
                    applied=True,
                    warnings=self.warnings,
                )
        self.state = state
        self.save_counters()
        finished = utcnow()
        values: dict[str, Any] = {
            "state": state.value,
            "finished_at": finished,
            "duration_ms": round((time.monotonic() - self.started) * 1000, 1),
            "worker_pid": None,
        }
        if self.ctx is not None:
            values["output_revision"] = self.ctx.revision
            values["steps"] = [s.model_dump(mode="json") for s in self.steps]
        if stop.error is not None:
            values["error"] = stop.error.model_dump(mode="json")
        if result is not None:
            values["result"] = result.model_dump(mode="json")
        self.save(**values)
        if state == S.COMPLETED:
            self.emit("agent.completed", result.summary if result else "Completed")
        elif state == S.CANCELLED:
            self.emit("agent.cancelled", result.summary if result else "Cancelled")
        else:
            message = stop.error.message if stop.error else "Failed"
            self.emit(
                "agent.failed",
                message,
                data={"error": stop.error.model_dump(mode="json") if stop.error else None},
            )

    # Stages

    def begin(self) -> None:
        self.emit("agent.started", f"Started: {self.row.request[:200]}")
        self.check()
        facts = self.facts()
        ctx = self.run_context(facts.revision)

        # Analysis: measure what the request needs (rules decide which measurements).
        self.to(S.ANALYZING)
        preliminary = classify(self.row.request, facts)
        task = preliminary.classification
        skip_baseline = task.deterministic and not task.needs_mutation
        measurements = (
            []
            if skip_baseline
            else self.o.analysis.required(
                self.row.request,
                facts,
                task.affected_track_ids,
                self.policy.profile.analysis_window_seconds,
                wants_masking=(
                    "masking" in task.required_analysis
                    or (task.category == "mixing" and task.complexity == "complex")
                ),
            )
        )
        self.emit(
            "agent.analysis.started",
            f"Taking {len(measurements)} measurement(s)" if measurements else "No baseline needed",
            data={"measurements": [m.label for m in measurements]},
        )
        results = self.o.analysis.collect(self.o.executor, ctx, measurements)
        self.analysis = self.o.analysis.summarize(results, facts.settings)
        self.steps += [r for _, r in results]
        self.save(analysis=[a.model_dump(mode="json") for a in self.analysis])
        self.save_steps()
        self.save_counters()
        issues = [i for a in self.analysis for i in a.issues]
        self.emit(
            "agent.analysis.completed",
            "Measured: " + ("; ".join(issues) if issues else "no technical issues found")
            if self.analysis
            else "Nothing to measure",
            data={"summaries": [a.model_dump(mode="json") for a in self.analysis]},
        )

        # Classification.
        self.check()
        self.to(S.CLASSIFYING)
        self.classified = preliminary
        task = self.maybe_recheck(task, facts)
        self.classification = task
        self.save(classification=task.model_dump(mode="json"))
        self.emit(
            "agent.task.classified",
            f"{task.category}, {task.complexity}"
            + (" (fixed plan, no model needed)" if task.deterministic else "")
            + f": {'; '.join(task.reasons[:3])}",
            data={"classification": task.model_dump(mode="json")},
        )
        if task.unsupported:
            raise _fail("unsupported_operation", task.unsupported)

        # Routing.
        self.check()
        self.to(S.ROUTING)
        memory_pressure = self.o.resources.sustained_pressure()
        decision = self.o.router.route(
            task,
            self.policy,
            lambda: self.cached_state("local"),
            lambda: self.cached_state("advanced"),
            memory_pressure=memory_pressure,
        )
        self.record_route(decision)
        self.loop(facts)

    def resume_after_approval(self) -> None:
        if self.state != S.VALIDATING or not self.row.plan:
            raise _fail("invalid_state", "The execution is not waiting for approval")
        plan = ProcessingPlan.model_validate(self.row.plan)
        if plan.id != self.approved_plan:
            raise _fail("invalid_state", "A different plan was approved")
        self.loop(self.facts(), approved=plan)

    def record_route(self, decision: RoutingDecision) -> None:
        self.routing.append(decision)
        if decision.provider == "local" and decision.warnings:
            self.degraded = True
            self.warnings += decision.warnings
        self.save(
            routing=[r.model_dump(mode="json") for r in self.routing],
            provider=decision.provider,
            model=decision.model,
        )
        kind: EventType = (
            "agent.provider.escalated"
            if decision.kind == "escalation"
            else "agent.provider.selected"
        )
        self.emit(
            kind,
            decision.reason
            + (f" Warning: {' '.join(decision.warnings)}" if decision.warnings else ""),
            data={"decision": decision.model_dump(mode="json")},
        )

    def cached_state(self, which: str) -> ProviderState:
        if which not in self._states:
            if which == "local":
                self._states[which] = self.o.local_state(self.policy, self.config)
            else:
                self._states[which] = self.o.advanced_state(self.policy, self.config)
        state: ProviderState = self._states[which]
        return state

    def maybe_recheck(self, task: TaskClassification, facts: SessionFacts) -> TaskClassification:
        """Ask the local model about a borderline score, only when its answer can change
        the route: auto mode with the cloud permitted."""
        if task.deterministic or not task.features.get("borderline") or self.policy.mode != "auto":
            return task
        if not cloud_permitted(self.policy)[0] or not self.cached_state("local").available:
            return task
        provider = providers.get_provider("ollama")
        request = StructuredRequest(
            project_id=self.project_id,
            system=CLASSIFY_SYSTEM,
            prompt=f"Request: {self.row.request}\nTracks: {len(facts.tracks)}",
            schema=CLASSIFY_SCHEMA,
            schema_name="classification",
            config=self.config,
            model=self.policy.local_model,
            num_ctx=1024,
            max_output_tokens=120,
            keep_alive=self.policy.keep_alive,
            timeout_seconds=min(60.0, max(5.0, self.deadline - time.monotonic())),
        )
        self.counters["provider_calls"] += 1
        try:
            with self.o.resources.slot("inference", self.token, self.deadline):
                response = provider.generate_structured(request, self.token)
            answer = json.loads(response.text)
            complexity = answer.get("complexity")
        except (AgentError, ValueError, AttributeError):
            return task
        if complexity not in ("simple", "moderate", "complex") or complexity == task.complexity:
            return task
        return task.model_copy(
            update={
                "complexity": complexity,
                "source": "rules+local_model",
                "reasons": [*task.reasons, f"local model rated it {complexity}"],
            }
        )

    def loop(self, facts: SessionFacts, approved: ProcessingPlan | None = None) -> None:
        assert self.classification is not None
        escalated_for_quality = any(r.kind == "escalation" for r in self.routing)
        plan: ProcessingPlan
        prepared: PreparedPlan | None = None
        # The last plan that was applied and evaluated, while a refinement is planned.
        applied: tuple[ProcessingPlan, list[StepResult], EvaluationReport | None] | None = None
        if approved is not None:
            plan = approved
        while True:
            self.check()
            if approved is None:
                try:
                    plan = self.plan(facts)
                    self.to(S.VALIDATING)
                    facts = self.facts()
                    prepared = self.validate(plan, facts)
                except _Stop as stop:
                    if applied is None or stop.state != S.FAILED:
                        raise
                    # The earlier changes stand: report them honestly rather than failing.
                    reason = stop.error.message if stop.error else "unknown error"
                    self.warnings.append(
                        f"A refinement could not be made ({reason}); the changes already "
                        "applied stay, with the quality issues listed."
                    )
                    self.complete(*applied)
                    return
                if prepared is None:
                    continue  # re-plan with feedback, or escalated: plan again
            else:
                # approve() already moved the execution to VALIDATING.
                facts = self.facts()
                prepared = self.validate(plan, facts, approved=True)
                approved = None
                if prepared is None:
                    continue
            assert prepared is not None

            # Execution.
            self.to(S.EXECUTING)
            ctx = self.run_context(facts.revision)
            results: list[StepResult] = []
            try:
                ctx.explanation = plan.summary or plan.objective or None
                self.o.executor.run(ctx, prepared.steps, results)
            finally:
                self.steps += results
                self.save_steps()
                self.save_counters()
            failed_change = next(
                (r for r in results if r.status == "failed" and r.changes_session), None
            )
            if failed_change is not None:
                raise _fail(
                    "step_failed",
                    f"{failed_change.tool} failed: "
                    f"{failed_change.error.message if failed_change.error else 'unknown error'}",
                    step_id=failed_change.step_id,
                )
            changed = any(r.changes_session and r.status == "completed" for r in results)
            if not changed or not plan.validation.evaluate:
                self.complete(plan, results, evaluation=None)
                return

            # Evaluation.
            self.to(S.EVALUATING)
            evaluation = self.evaluate(plan, facts)
            if evaluation is None or evaluation.passed:
                self.complete(plan, results, evaluation)
                return
            task = self.classification
            if task.deterministic:
                self.complete(plan, results, evaluation)
                return
            applied = (plan, results, evaluation)
            if self.counters["refinements"] < self.limits.max_refinements:
                self.to(S.REFINING)
                self.counters["refinements"] += 1
                self.save_counters()
                self.feedback = [
                    "The previous plan was applied. Quality checks failed: "
                    + "; ".join(c.message for c in evaluation.checks if not c.passed)
                    + ". Plan a correction on top of the current state; do not repeat the "
                    "same changes."
                ]
                self.emit(
                    "agent.refinement.started",
                    f"Refinement {self.counters['refinements']} of {self.limits.max_refinements}: "
                    + ", ".join(evaluation.regressions or ["targets not met"]),
                )
                facts = self.facts()
                continue
            if not escalated_for_quality:
                escalation = self.o.router.escalate(
                    self.decision,  # type: ignore[arg-type]
                    self.policy,
                    lambda: self.cached_state("advanced"),
                    "Quality targets were still missed after "
                    f"{self.counters['refinements']} local refinement(s); Codex diagnoses it",
                )
                if escalation is not None:
                    escalated_for_quality = True
                    self.to(S.ROUTING, "Escalating after repeated quality failures")
                    self.counters["escalations"] += 1
                    self.record_route(escalation)
                    self.feedback = [
                        "Earlier plans by a smaller model did not meet the quality checks: "
                        + "; ".join(c.message for c in evaluation.checks if not c.passed)
                        + ". Diagnose why and plan a correction on top of the current state."
                    ]
                    facts = self.facts()
                    continue
            self.complete(plan, results, evaluation)
            return

    # Planning

    def plan(self, facts: SessionFacts) -> ProcessingPlan:
        assert self.classification is not None
        task = self.classification
        self.counters["iterations"] += 1
        if self.counters["iterations"] > self.limits.max_iterations:
            raise _fail(
                "iteration_limit",
                f"The execution reached its limit of {self.limits.max_iterations} iterations",
            )
        if self.state != S.PLANNING:
            self.to(S.PLANNING)
        decision = self.decision
        assert decision is not None
        role: PlanningRole | None = None
        model_summary = ""
        if decision.provider == "deterministic":
            assert self.classified is not None
            draft = PlanDraft(
                objective=self.classified.objective or task.intent,
                summary="",
                steps=self.classified.steps,
            )
            tools = sorted({s.tool for s in draft.steps})
            model = None
        else:
            role = planning_role(task)
            draft, model = self.ask_provider(role, facts)
            model_summary = draft.summary
            tools = role.tool_names(facts)
        previous = self.plans[-1]["id"] if self.plans else None
        # The role's targets (mastering: the project's loudness and ceiling), refined by
        # whatever the model set explicitly.
        expected = role.expected(self.settings) if role else ExpectedOutcome()
        if draft.expected is not None:
            expected = expected.model_copy(
                update=draft.expected.model_dump(exclude_unset=True, exclude_none=True)
            )
        plan = ProcessingPlan(
            id=uuid.uuid4().hex,
            project_id=self.project_id,
            session_id=facts.session_id,
            expected_revision=facts.revision,
            request=self.row.request,
            provider=decision.provider,
            model=model,
            classification=task,
            objective=draft.objective,
            summary=model_summary,
            analysis=self.analysis,
            steps=draft.steps,
            expected=expected,
            validation=ValidationRequirements(
                true_peak_ceiling_dbtp=self.settings.true_peak_ceiling_db
            ),
            constraints=ExecutionConstraints(
                max_steps=self.limits.max_steps,
                max_tool_calls=self.limits.max_tool_calls,
                timeout_seconds=self.limits.timeout_seconds,
                allowed_tools=tools,
                analysis_window_seconds=self.policy.profile.analysis_window_seconds,
            ),
            attempt=len(self.plans) + 1,
            refines=previous,
        )
        self.plans.append(plan.model_dump(mode="json"))
        self.save(plan=plan.model_dump(mode="json"), plans=self.plans)
        self.save_counters()
        self.emit(
            "agent.plan.created",
            f"Plan {plan.attempt}: {plan.objective} ({len(plan.steps)} step(s))",
            data={
                "plan_id": plan.id,
                "steps": [
                    {"id": s.id, "tool": s.tool, "arguments": s.arguments, "purpose": s.purpose}
                    for s in plan.steps
                ],
                "planning": self.last_planning if decision.provider != "deterministic" else None,
            },
        )
        return plan

    def ask_provider(self, role: PlanningRole, facts: SessionFacts) -> tuple[PlanDraft, str | None]:
        """Ask the routed provider for a plan, with bounded retries and escalation."""
        retries = self.limits.max_provider_retries
        attempt = 0
        while True:
            self.check()
            decision = self.decision
            assert decision is not None and decision.provider in PROVIDER_IDS
            provider = providers.get_provider(PROVIDER_IDS[decision.provider])
            model = decision.model if decision.provider == "local" else self.config.codex.model
            tokens = (
                self.limits.local_context_tokens
                if decision.provider == "local"
                else self.limits.advanced_context_tokens
            )
            context_request = ContextRequest(
                request=self.row.request,
                facts=facts,
                classification=self.classification,  # type: ignore[arg-type]
                analysis=self.analysis,
                tools=[self.o.registry.get(n) for n in role.tool_names(facts)],
                rules=BASE_RULES,
                preferences=list(facts.preferences),
                feedback=self.feedback,
                previous_steps=[
                    {"tool": s.tool, "arguments": s.arguments, "status": s.status}
                    for s in self.steps
                    if not s.step_id.startswith("analysis:")
                ],
            )
            self.counters["provider_calls"] += 1
            self.save_counters()
            problem: str
            try:
                result = self.o.planner.plan(
                    provider,
                    decision.provider,
                    self.config,
                    model,
                    self.project_id,
                    role.instructions,
                    context_request,
                    context_tokens=tokens,
                    max_steps=self.limits.max_steps,
                    cancel=self.token,
                    deadline=self.deadline,
                    keep_alive=self.policy.keep_alive,
                    scratch_id=self.id.replace("-", ""),
                )
                self.last_planning = {
                    "provider": provider.info.id,
                    "duration_seconds": round(result.duration_seconds, 3),
                    "context_tokens": result.context.tokens,
                    "context_budget": result.context.budget,
                    "compression": result.context.compression,
                    "dropped": result.context.dropped,
                    "input_tokens": result.input_tokens,
                    "output_tokens": result.output_tokens,
                }
                return result.draft, result.model or model
            except ContextBudgetExceededError as exc:
                problem = f"The task does not fit the {decision.provider} context budget ({exc})"
                if self.try_escalate(problem):
                    continue
                raise _fail("context_overflow", problem) from exc
            except PlanParseError as exc:
                problem = f"{provider.info.name} returned an unusable plan: {exc}"
                self.feedback.append(
                    f"Your last answer was not a valid plan ({exc}). Answer with one JSON object "
                    "that matches the schema."
                )
            except AgentError as exc:
                if exc.code == "cancelled" or self.token.cancelled:
                    self.check()
                    raise _Stop(S.CANCELLED) from exc
                problem = f"{provider.info.name}: {exc.message}"
                if not exc.retryable:
                    if self.try_escalate(problem):
                        continue
                    raise _fail(exc.code, exc.message, retryable=exc.retryable) from exc
            attempt += 1
            if attempt <= retries:
                self.emit(
                    "agent.provider.retry",
                    f"{problem}. Retrying ({attempt} of {retries}).",
                )
                continue
            if self.try_escalate(f"{problem} (after {attempt} attempt(s))"):
                attempt = 0
                continue
            raise _fail("invalid_model_output", problem, retryable=True)

    def try_escalate(self, reason: str) -> bool:
        decision = self.decision
        if decision is None:
            return False
        escalation = self.o.router.escalate(
            decision, self.policy, lambda: self.cached_state("advanced"), reason
        )
        if escalation is None:
            return False
        self.to(S.ROUTING, "Escalating to the advanced provider")
        self.counters["escalations"] += 1
        self.record_route(escalation)
        self.degraded = False
        self.to(S.PLANNING)
        return True

    # Validation

    def validate(
        self, plan: ProcessingPlan, facts: SessionFacts, *, approved: bool = False
    ) -> PreparedPlan | None:
        """Validate; on errors return None after arranging a re-plan, or stop."""
        assert self.classification is not None
        prepared = self.o.validator.validate(
            plan,
            facts,
            self.policy.approval_mode,
            export_requested=self.classification.category == "export",
            failed_operations=frozenset(self.ctx.failed_operations if self.ctx else ()),
        )
        report = prepared.report
        self.save(validation=report.model_dump(mode="json"))
        if report.errors:
            self.validation_failures.append(report.model_dump(mode="json"))
            self.save(validation_failures=self.validation_failures)
            messages = [f"{i.step_id or 'plan'}: {i.message}" for i in report.errors]
            self.emit(
                "agent.plan.rejected",
                f"Plan rejected: {'; '.join(messages[:4])}",
                data={"issues": [i.model_dump(mode="json") for i in report.issues]},
            )
            if plan.provider == "deterministic":
                stale = any(i.code == "stale_revision" for i in report.errors)
                # The session moved on between reading and validating: rebuild once.
                if stale and not approved and len(self.validation_failures) <= 1:
                    self.classified = classify(self.row.request, facts)
                    self.to(S.PLANNING, "The session changed meanwhile: planning again")
                    return None
                raise _fail("invalid_plan", "The request cannot be applied: " + "; ".join(messages))
            if approved:
                raise _fail(
                    "stale_plan",
                    "The approved plan no longer fits the session: " + "; ".join(messages),
                )
            planning_failures = len(self.validation_failures)
            self.feedback = [
                "Your previous plan was rejected by validation: "
                + "; ".join(messages)
                + ". Fix these problems."
            ]
            if planning_failures <= self.limits.max_provider_retries:
                self.to(S.PLANNING, "Plan rejected: asking for a corrected plan")
                return None
            if self.try_escalate(
                f"The local model's plans failed validation {planning_failures} time(s)"
            ):
                return None
            raise _fail("invalid_plan", "No valid plan: " + "; ".join(messages))

        self.emit(
            "agent.plan.validated",
            f"Plan valid ({len(prepared.steps)} step(s), revision {report.checked_revision})",
            data={
                "order": report.order,
                "steps": [
                    {"id": s.id, "tool": s.tool, "arguments": s.arguments} for s in prepared.steps
                ],
                "approval": prepared.approval.model_dump(mode="json"),
            },
        )
        plan.approval = prepared.approval
        self.plans[-1] = plan.model_dump(mode="json")
        self.save(plan=plan.model_dump(mode="json"), plans=self.plans)

        if report.policy_issues:
            proposal = ExecutionResult(
                outcome="not_applied",
                summary="Analysis-only mode: the plan below was validated but not applied. "
                + (plan.summary or plan.objective),
                model_summary=plan.summary or None,
                warnings=[i.message for i in report.policy_issues],
                degraded=self.degraded,
            )
            raise _Stop(S.COMPLETED, result=proposal)
        if prepared.approval.required and not approved:
            self.to(S.AWAITING_APPROVAL, prepared.approval.reason)
            self.emit(
                "agent.approval.required",
                f"Waiting for approval: {prepared.approval.reason}",
                data={
                    "plan_id": plan.id,
                    "steps": prepared.approval.steps_needing_approval,
                },
            )
            self.save_counters()
            raise _Pause()
        return prepared

    # Evaluation

    def evaluate(self, plan: ProcessingPlan, facts: SessionFacts) -> EvaluationReport | None:
        before = next((a.metrics for a in self.analysis if a.scope == "mix"), None)
        if before is None:
            return None
        self.relieve_memory()
        window = min(self.policy.profile.analysis_window_seconds, max(facts.duration_seconds, 0.1))
        ctx = self.run_context(self.ctx.revision if self.ctx else facts.revision)
        preview = self.o.executor.call(
            ctx,
            "render_preview",
            {"session_id": facts.session_id, "start_seconds": 0.0, "duration_seconds": window},
            step_id=f"evaluation:{self.counters['refinements']}",
            purpose="Render and measure the result",
        )
        self.steps.append(preview)
        self.save_steps()
        self.save_counters()
        if preview.status != "completed" or not preview.result:
            self.warnings.append("The preview render failed, so the result was not evaluated")
            return None
        self.preview_render_id = preview.result.get("render_id")
        after = preview.result.get("analysis") or {}
        task = self.classification
        evaluation = self.o.evaluation.evaluate(
            before,
            after,
            plan.expected,
            plan.validation,
            loudness_change_intended=bool(
                task and (task.deterministic or task.category == "mastering")
            ),
        )
        self.evaluation = evaluation
        self.save(evaluation=evaluation.model_dump(mode="json"))
        self.emit(
            "agent.evaluation.completed",
            ("Quality checks passed" if evaluation.passed else "Quality checks failed: ")
            + ("" if evaluation.passed else ", ".join(evaluation.regressions or ["target missed"])),
            data={"evaluation": evaluation.model_dump(mode="json")},
        )
        return evaluation

    def relieve_memory(self) -> None:
        """Before heavy DSP on a small machine: unload the local model if memory is tight."""
        if not self.policy.profile.unload_model_under_pressure:
            return
        if not any(r.provider == "local" for r in self.routing):
            return
        if self.o.resources.memory().pressure not in ("warning", "critical"):
            return
        provider = providers.get_provider("ollama")
        if provider.unload_model(self.config, self.policy.local_model):
            self.emit(
                "agent.resources.waiting",
                f"Memory is tight: unloaded {self.policy.local_model} before rendering",
            )

    # Results

    def complete(
        self,
        plan: ProcessingPlan,
        results: list[StepResult],
        evaluation: EvaluationReport | None,
    ) -> None:
        applied = any(r.changes_session and r.status == "completed" for r in self.steps)
        lines: list[str] = []
        for step in results:
            if step.status == "completed":
                lines.append(step.summary)
                if step.tool in ("analyze_mix", "analyze_track") and step.result:
                    issues = AnalysisRole.issues(
                        "mix" if step.tool == "analyze_mix" else "track",
                        step.result,
                        self.settings,
                    )
                    if issues:
                        lines.append("Issues: " + "; ".join(issues))
            elif step.status in ("failed", "skipped"):
                lines.append(step.summary)
        if not results and plan.summary:
            lines.append(plan.summary)
        outcome: Outcome = "success"
        warnings = list(self.warnings)
        if evaluation is not None:
            failed = [c.message for c in evaluation.checks if not c.passed]
            if failed:
                outcome = "issues"
                warnings += failed
                lines.append("Quality checks failed: " + "; ".join(failed))
            else:
                lines.append("Quality checks passed (measurements only; listen to the preview).")
        if any(r.status == "failed" for r in results):
            outcome = "issues"
        if self.degraded:
            warnings.append(
                "This task was classified as complex but ran on the local model because cloud "
                "escalation was not available; review the result carefully."
            )
            if outcome == "success":
                outcome = "issues" if evaluation is not None and not evaluation.passed else outcome
        result = ExecutionResult(
            outcome=outcome,
            summary=" ".join(lines) or plan.objective,
            model_summary=plan.summary or None,
            applied=applied,
            warnings=warnings,
            degraded=self.degraded,
            preview_render_id=self.preview_render_id,
        )
        raise _Stop(S.COMPLETED, result=result)


# The process-wide orchestrator (one scheduler and one resource manager per process).

_instance: AgentOrchestrator | None = None
_instance_lock = threading.Lock()


def get_orchestrator() -> AgentOrchestrator:
    global _instance
    with _instance_lock:
        if _instance is None:
            _instance = AgentOrchestrator()
        return _instance


def set_orchestrator(orchestrator: AgentOrchestrator | None) -> AgentOrchestrator | None:
    """Replace the shared orchestrator (tests). Returns the previous one."""
    global _instance
    with _instance_lock:
        previous, _instance = _instance, orchestrator
    return previous
