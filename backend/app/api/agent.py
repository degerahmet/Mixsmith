"""Agent orchestration: start an execution, follow it, approve or reject its plan,
cancel it, revert its changes, and read provider and resource status.

An execution runs in the background (202 Accepted). Follow it with
``GET .../executions/{id}`` or the event log ``GET .../executions/{id}/events?after=N``,
which can long-poll (``wait=``) until a newer event arrives. Phase 7 adds an SSE stream
over the same events.
"""

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import ValidationError

from app.agents import providers, repository
from app.agents.config import (
    AgentConfigUpdate,
    AssistantConfigUpdate,
    load_config,
    update_config,
)
from app.agents.orchestrator import AgentOrchestrator, OrchestratorError, get_orchestrator
from app.agents.policies import AgentPolicy
from app.agents.router import cloud_permitted
from app.agents.schemas import (
    AnalysisSummary,
    EvaluationReport,
    ExecutionError,
    ExecutionResult,
    ExecutionState,
    ProcessingPlan,
    RoutingDecision,
    StepResult,
    TaskClassification,
    ValidationReport,
)
from app.api.projects import get_project
from app.core.deps import SessionDep
from app.models import AgentExecution
from app.schemas.agent import (
    AgentExecutionCreate,
    AgentExecutionList,
    AgentExecutionRead,
    AgentExecutionSummary,
    AgentStatus,
    ApproveRequest,
    EffectiveAgentConfig,
    EventList,
    ExecutionCounters,
    PlanRead,
    ProviderRoleStatus,
    RejectRequest,
    RoutingRead,
)

router = APIRouter(tags=["agent"])

ERRORS: dict[int | str, dict[str, object]] = {
    404: {"description": "Project, session, or execution not found"},
    409: {"description": "The execution is not in a state that allows this"},
}
MAX_WAIT_SECONDS = 25.0


def _orchestrator() -> AgentOrchestrator:
    return get_orchestrator()


def _http(exc: OrchestratorError) -> HTTPException:
    return HTTPException(exc.status, exc.message)


def _summary(row: AgentExecution) -> AgentExecutionSummary:
    result = row.result or {}
    return AgentExecutionSummary(
        id=row.id,
        project_id=row.project_id,
        session_id=row.session_id,
        request=row.request,
        mode=row.mode,
        approval_mode=row.approval_mode,
        priority=row.priority,
        state=ExecutionState(row.state),
        provider=row.provider,
        model=row.model,
        outcome=result.get("outcome"),
        summary=result.get("summary") or (row.error or {}).get("message"),
        created_at=row.created_at,
        finished_at=row.finished_at,
        duration_ms=row.duration_ms,
    )


def to_read(row: AgentExecution, orchestrator: AgentOrchestrator) -> AgentExecutionRead:
    state = ExecutionState(row.state)
    result = ExecutionResult.model_validate(row.result) if row.result else None
    revertible = bool(
        row.snapshot
        and state in (ExecutionState.COMPLETED, ExecutionState.FAILED, ExecutionState.CANCELLED)
        and not (result and result.reverted_at)
    )
    return AgentExecutionRead(
        **_summary(row).model_dump(),
        classification=TaskClassification.model_validate(row.classification)
        if row.classification
        else None,
        routing=[RoutingDecision.model_validate(r) for r in row.routing or []],
        analysis=[AnalysisSummary.model_validate(a) for a in row.analysis or []],
        plan=ProcessingPlan.model_validate(row.plan) if row.plan else None,
        plan_count=len(row.plans or []),
        validation=ValidationReport.model_validate(row.validation) if row.validation else None,
        validation_failures=[
            ValidationReport.model_validate(v) for v in row.validation_failures or []
        ],
        steps=[StepResult.model_validate(s) for s in row.steps or []],
        evaluation=EvaluationReport.model_validate(row.evaluation) if row.evaluation else None,
        result=result,
        error=ExecutionError.model_validate(row.error) if row.error else None,
        counters=ExecutionCounters(
            iterations=row.iterations,
            refinements=row.refinements,
            tool_calls=row.tool_calls,
            provider_calls=row.provider_calls,
            escalations=row.escalations,
        ),
        base_revision=row.base_revision,
        output_revision=row.output_revision,
        revertible=revertible,
        queue_position=orchestrator.queue_position(row.id)
        if state == ExecutionState.PENDING
        else None,
        started_at=row.started_at,
        updated_at=row.updated_at,
    )


def _load(db: SessionDep, project_id: str, execution_id: str) -> AgentExecution:
    get_project(db, project_id)
    row = repository.get(db, project_id, execution_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Execution not found")
    return _orchestrator().refresh(db, row)


# Executions


@router.post(
    "/projects/{project_id}/agent/executions",
    response_model=AgentExecutionRead,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Start an agent execution (runs in the background)",
    responses=ERRORS,
)
def start_execution(
    project_id: str, payload: AgentExecutionCreate, db: SessionDep
) -> AgentExecutionRead:
    project = get_project(db, project_id)
    orchestrator = _orchestrator()
    try:
        row = orchestrator.start(db, project, payload)
    except OrchestratorError as exc:
        raise _http(exc) from exc
    return to_read(row, orchestrator)


@router.get(
    "/projects/{project_id}/agent/executions",
    response_model=AgentExecutionList,
    summary="Execution history, most recent first",
    responses=ERRORS,
)
def list_executions(
    project_id: str,
    db: SessionDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> AgentExecutionList:
    get_project(db, project_id)
    orchestrator = _orchestrator()
    rows, total = repository.list_for_project(db, project_id, offset=offset, limit=limit)
    items = [_summary(orchestrator.refresh(db, row)) for row in rows]
    return AgentExecutionList(items=items, total=total, offset=offset, limit=limit)


@router.get(
    "/projects/{project_id}/agent/executions/{execution_id}",
    response_model=AgentExecutionRead,
    summary="One execution: state, routing, plan, steps, evaluation, result",
    responses=ERRORS,
)
def read_execution(project_id: str, execution_id: str, db: SessionDep) -> AgentExecutionRead:
    return to_read(_load(db, project_id, execution_id), _orchestrator())


@router.get(
    "/projects/{project_id}/agent/executions/{execution_id}/plan",
    response_model=PlanRead,
    summary="The current processing plan and every earlier plan of the execution",
    responses=ERRORS,
)
def read_plan(project_id: str, execution_id: str, db: SessionDep) -> PlanRead:
    row = _load(db, project_id, execution_id)
    return PlanRead(
        execution_id=row.id,
        state=ExecutionState(row.state),
        plan=ProcessingPlan.model_validate(row.plan) if row.plan else None,
        plans=[ProcessingPlan.model_validate(p) for p in row.plans or []],
        validation=ValidationReport.model_validate(row.validation) if row.validation else None,
    )


@router.get(
    "/projects/{project_id}/agent/executions/{execution_id}/routing",
    response_model=RoutingRead,
    summary="How the task was classified and which provider was chosen, with reasons",
    responses=ERRORS,
)
def read_routing(project_id: str, execution_id: str, db: SessionDep) -> RoutingRead:
    row = _load(db, project_id, execution_id)
    return RoutingRead(
        execution_id=row.id,
        classification=TaskClassification.model_validate(row.classification)
        if row.classification
        else None,
        decisions=[RoutingDecision.model_validate(r) for r in row.routing or []],
    )


@router.get(
    "/projects/{project_id}/agent/executions/{execution_id}/events",
    response_model=EventList,
    summary="Structured events after a sequence number (long-polls with wait=)",
    responses=ERRORS,
)
def read_events(
    project_id: str,
    execution_id: str,
    db: SessionDep,
    after: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=1000)] = 500,
    wait: Annotated[float, Query(ge=0, le=MAX_WAIT_SECONDS)] = 0.0,
) -> EventList:
    row = _load(db, project_id, execution_id)
    orchestrator = _orchestrator()
    events = orchestrator.events.list(db, row.id, project_id, after=after, limit=limit)
    if (
        not events
        and wait > 0
        and ExecutionState(row.state)
        not in (
            ExecutionState.COMPLETED,
            ExecutionState.FAILED,
            ExecutionState.CANCELLED,
        )
    ):
        orchestrator.events.wait_for(row.id, after, wait)
        events = orchestrator.events.list(db, row.id, project_id, after=after, limit=limit)
        db.refresh(row)
    return EventList(
        execution_id=row.id,
        state=ExecutionState(row.state),
        events=events,
        last_seq=events[-1].seq if events else after,
    )


@router.post(
    "/projects/{project_id}/agent/executions/{execution_id}/approve",
    response_model=AgentExecutionRead,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Approve the plan that is waiting; it is validated again, then runs",
    responses=ERRORS,
)
def approve_execution(
    project_id: str, execution_id: str, payload: ApproveRequest, db: SessionDep
) -> AgentExecutionRead:
    project = get_project(db, project_id)
    orchestrator = _orchestrator()
    try:
        row = orchestrator.approve(db, project, execution_id, payload.plan_id)
    except OrchestratorError as exc:
        raise _http(exc) from exc
    return to_read(row, orchestrator)


@router.post(
    "/projects/{project_id}/agent/executions/{execution_id}/reject",
    response_model=AgentExecutionRead,
    summary="Reject the plan that is waiting; nothing is changed",
    responses=ERRORS,
)
def reject_execution(
    project_id: str, execution_id: str, payload: RejectRequest, db: SessionDep
) -> AgentExecutionRead:
    project = get_project(db, project_id)
    orchestrator = _orchestrator()
    try:
        row = orchestrator.reject(db, project, execution_id, payload.reason)
    except OrchestratorError as exc:
        raise _http(exc) from exc
    return to_read(row, orchestrator)


@router.post(
    "/projects/{project_id}/agent/executions/{execution_id}/cancel",
    response_model=AgentExecutionRead,
    summary="Cancel an execution (queued, running, or awaiting approval)",
    responses=ERRORS,
)
def cancel_execution(project_id: str, execution_id: str, db: SessionDep) -> AgentExecutionRead:
    project = get_project(db, project_id)
    orchestrator = _orchestrator()
    try:
        row = orchestrator.cancel(db, project, execution_id)
    except OrchestratorError as exc:
        raise _http(exc) from exc
    return to_read(row, orchestrator)


@router.post(
    "/projects/{project_id}/agent/executions/{execution_id}/revert",
    response_model=AgentExecutionRead,
    summary="Put the session's mixer settings back to how they were before the execution",
    responses=ERRORS,
)
def revert_execution(project_id: str, execution_id: str, db: SessionDep) -> AgentExecutionRead:
    project = get_project(db, project_id)
    orchestrator = _orchestrator()
    try:
        row = orchestrator.revert(db, project, execution_id)
    except OrchestratorError as exc:
        raise _http(exc) from exc
    return to_read(row, orchestrator)


# Status and configuration


def _effective(policy: AgentPolicy) -> EffectiveAgentConfig:
    config = load_config()
    return EffectiveAgentConfig(
        mode=policy.mode,
        approval_mode=policy.approval_mode,
        hardware_profile=policy.profile.name,
        allow_cloud_escalation=policy.allow_cloud_escalation,
        cloud_consent=policy.codex_consent,
        codex_enabled=policy.codex_enabled,
        local_model=policy.local_model,
        keep_alive=policy.keep_alive,
        limits={
            **policy.limits.__dict__,
            "max_local_inference_jobs": policy.max_local_inference_jobs,
            "max_audio_processing_jobs": policy.max_audio_processing_jobs,
        },
        profile=policy.profile.__dict__,
        overrides=config.agent,
    )


@router.get(
    "/agent/status",
    response_model=AgentStatus,
    summary="Effective configuration, provider availability, resources, and the queue",
)
def agent_status(refresh: Annotated[bool, Query()] = False) -> AgentStatus:
    orchestrator = _orchestrator()
    policy = orchestrator.policy()
    config = load_config()
    if refresh:
        providers.clear_cache()
    local = orchestrator.local_state(policy, config)
    advanced = orchestrator.advanced_state(policy, config)
    permitted, why_not = cloud_permitted(policy)
    return AgentStatus(
        config=_effective(policy),
        providers=[
            ProviderRoleStatus(
                role="local",
                provider="ollama",
                inference="local",
                enabled=True,
                available=local.available,
                model=local.model,
                message=local.reason,
                capabilities=local.capabilities,
            ),
            ProviderRoleStatus(
                role="advanced",
                provider="codex",
                inference="cloud",
                enabled=policy.codex_enabled,
                available=advanced.available,
                model=advanced.model,
                message=advanced.reason or why_not,
                may_escalate=permitted and advanced.available,
            ),
        ],
        resources=orchestrator.resources.status(),
        queue=orchestrator.scheduler.status(),
    )


@router.get("/agent/resources", summary="Memory, slots, and the execution queue")
def agent_resources() -> dict[str, object]:
    orchestrator = _orchestrator()
    status_ = orchestrator.resources.status()
    status_["queue"] = orchestrator.scheduler.status()
    return status_


@router.get(
    "/agent/config",
    response_model=EffectiveAgentConfig,
    summary="Effective agent configuration (startup defaults plus saved overrides)",
)
def read_agent_config() -> EffectiveAgentConfig:
    return _effective(_orchestrator().policy())


@router.patch(
    "/agent/config",
    response_model=EffectiveAgentConfig,
    summary="Change mode, approval, hardware profile, cloud escalation, or the local model",
)
def change_agent_config(payload: AgentConfigUpdate) -> EffectiveAgentConfig:
    try:
        update_config(AssistantConfigUpdate(agent=payload))
    except ValidationError as exc:
        first = exc.errors()[0]
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, str(first["msg"]).removeprefix("Value error, ")
        ) from exc
    providers.clear_cache()
    orchestrator = _orchestrator()
    policy = orchestrator.policy()
    orchestrator.apply_profile(policy)
    return _effective(policy)
