"""Unit tests of the orchestration parts: classification, routing, plan validation, the
state machine, resource slots, the scheduler, plan parsing, and context budgets."""

import threading
import time
from dataclasses import replace
from typing import Any

import pytest

from app.agents.base import CancelToken
from app.agents.classifier import classify
from app.agents.config import AgentConfig, AssistantConfig, CodexConfig
from app.agents.context import (
    ContextBudgetExceededError,
    ContextBuilder,
    ContextRequest,
    load_facts,
)
from app.agents.planner import PlanParseError, draft_schema, parse_draft
from app.agents.policies import (
    PROFILES,
    AgentPolicy,
    effective_policy,
    needs_approval,
    tool_risk,
)
from app.agents.resources import (
    MemoryStatus,
    ResourceLimits,
    ResourceManager,
    ResourceUnavailableError,
)
from app.agents.router import ProviderState, Router, RoutingError, cloud_permitted
from app.agents.scheduler import ExecutionScheduler
from app.agents.schemas import (
    ExecutionConstraints,
    ExecutionState,
    PlanStep,
    ProcessingPlan,
    TaskClassification,
)
from app.agents.state_machine import InvalidTransitionError, check_transition
from app.agents.validator import PlanValidator
from app.tools.studio import REGISTRY
from tests.agent_helpers import calm_memory
from tests.conftest import TestingSession

S = ExecutionState


def policy(**changes: Any) -> AgentPolicy:
    base = effective_policy(AssistantConfig())
    return replace(base, **changes)


def facts_for(project: dict[str, Any]) -> Any:
    with TestingSession() as db:
        return load_facts(db, project["id"], project["session_id"])


# Classification


@pytest.mark.parametrize(
    ("request_text", "tool"),
    [
        ("Measure the integrated LUFS", "analyze_mix"),
        ("Detect clipping in the mix", "analyze_mix"),
        ("Increase vocal gain by 2 dB", "set_track_gain"),
        ("Mute the drums", "set_track_mute"),
    ],
)
def test_simple_requests_become_fixed_plans(
    studio: dict[str, Any], request_text: str, tool: str
) -> None:
    result = classify(request_text, facts_for(studio))
    assert result.classification.deterministic is True
    assert [step.tool for step in result.steps] == [tool]


def test_unsupported_formats_are_named(studio: dict[str, Any]) -> None:
    result = classify("Convert the mix from WAV to MP3", facts_for(studio))
    assert result.classification.unsupported


@pytest.mark.parametrize(
    "request_text",
    [
        "Resolve frequency masking between the vocals and the bass",
        "Mix these stems into a balanced, punchy, radio-ready track",
        "Match the reference track's tonal balance and loudness strategy",
        "Make it louder but keep the dynamics and stay under -1 dBTP",
    ],
)
def test_complex_requests(studio: dict[str, Any], request_text: str) -> None:
    result = classify(request_text, facts_for(studio))
    assert result.classification.complexity == "complex", result.classification.reasons
    assert result.classification.deterministic is False


def test_several_actions_are_not_a_fixed_plan(studio: dict[str, Any]) -> None:
    result = classify("Mute the drums and raise the vocal by 2 dB", facts_for(studio))
    assert result.classification.deterministic is False


# Routing


def task(complexity: str = "simple", deterministic: bool = False) -> TaskClassification:
    return TaskClassification(
        category="mixing",
        complexity=complexity,  # type: ignore[arg-type]
        intent="test",
        deterministic=deterministic,
        needs_mutation=True,
    )


def up() -> ProviderState:
    return ProviderState(True, "fake-model")


def down() -> ProviderState:
    return ProviderState(False, None, "not running")


def test_deterministic_tasks_need_no_model() -> None:
    decision = Router().route(task(deterministic=True), policy(), down, down)
    assert decision.provider == "deterministic"


def test_local_mode_uses_ollama_and_fails_without_it() -> None:
    router = Router()
    assert router.route(task("complex"), policy(mode="local"), up, up).provider == "local"
    with pytest.raises(RoutingError) as error:
        router.route(task(), policy(mode="local"), down, up)
    assert error.value.code == "provider_unavailable"


def test_advanced_mode_needs_consent_and_codex() -> None:
    router = Router()
    with pytest.raises(RoutingError) as error:
        router.route(task(), policy(mode="advanced", codex_consent=False), up, up)
    assert error.value.code == "consent_required"
    allowed = policy(mode="advanced", codex_consent=True)
    assert router.route(task(), allowed, up, up).provider == "advanced"
    with pytest.raises(RoutingError):
        router.route(task(), allowed, up, down)


def test_auto_mode_routes_by_complexity_and_permission() -> None:
    router = Router()
    permitted = policy(codex_consent=True, allow_cloud_escalation=True)
    assert router.route(task("simple"), permitted, up, up).provider == "local"
    assert router.route(task("complex"), permitted, up, up).provider == "advanced"
    # Without permission a complex task stays local, with a warning (never silent).
    local = router.route(task("complex"), policy(), up, up)
    assert local.provider == "local" and local.warnings
    # No local model: fall back to Codex only when permitted.
    assert router.route(task("simple"), permitted, down, up).provider == "advanced"
    with pytest.raises(RoutingError):
        router.route(task("simple"), policy(), down, up)


def test_escalation_only_from_auto_and_local() -> None:
    router = Router()
    permitted = policy(codex_consent=True, allow_cloud_escalation=True)
    initial = router.route(task(), permitted, up, up)
    assert router.escalate(initial, permitted, up, "invalid plans") is not None
    assert router.escalate(initial, policy(), up, "invalid plans") is None
    assert router.escalate(initial, replace(permitted, mode="local"), up, "x") is None
    assert router.escalate(initial, permitted, down, "x") is None


def test_cloud_permission_reasons() -> None:
    assert cloud_permitted(policy(codex_enabled=False))[0] is False
    assert cloud_permitted(policy(allow_cloud_escalation=False, codex_consent=True))[0] is False
    assert cloud_permitted(policy(allow_cloud_escalation=True, codex_consent=False))[0] is False
    assert cloud_permitted(policy(allow_cloud_escalation=True, codex_consent=True)) == (True, None)


def test_policy_follows_saved_overrides() -> None:
    config = AssistantConfig(
        agent=AgentConfig(mode="advanced", hardware_profile="performance"),
        codex=CodexConfig(cloud_consent=True),
    )
    resolved = effective_policy(config)
    assert resolved.mode == "advanced"
    assert resolved.profile.name == "performance"
    assert resolved.codex_consent is True
    assert effective_policy(AssistantConfig()).profile.name == "low_memory"


# Validation


def make_plan(facts: Any, steps: list[dict[str, Any]], **changes: Any) -> ProcessingPlan:
    body: dict[str, Any] = {
        "id": "p1",
        "project_id": facts.project_id,
        "session_id": facts.session_id,
        "expected_revision": facts.revision,
        "request": "test",
        "provider": "local",
        "classification": task(),
        "objective": "test",
        "steps": [PlanStep(id=s.pop("id", f"s{i}"), **s) for i, s in enumerate(steps)],
        "constraints": ExecutionConstraints(
            max_steps=20,
            max_tool_calls=20,
            timeout_seconds=300,
            allowed_tools=REGISTRY.names(),
            analysis_window_seconds=30,
        ),
    }
    body.update(changes)
    return ProcessingPlan(**body)


def codes(report: Any) -> set[str]:
    return {issue.code for issue in report.issues}


def test_valid_plan_is_filled_in_and_ordered(studio: dict[str, Any]) -> None:
    facts = facts_for(studio)
    vocals = studio["tracks"]["Vocals"]["id"]
    steps: list[dict[str, Any]] = [
        {
            "id": "b",
            "tool": "set_track_gain",
            "arguments": {"track_id": vocals, "gain_db": 1},
            "depends_on": ["a"],
        },
        {"id": "a", "tool": "analyze_track", "arguments": {"track_id": vocals}},
    ]
    plan = make_plan(facts, steps)
    prepared = PlanValidator(REGISTRY).validate(plan, facts, "automatic_preview")
    assert prepared.report.valid, prepared.report.issues
    assert [s.id for s in prepared.steps] == ["a", "b"]
    gain = prepared.steps[1].arguments
    assert gain["project_id"] == studio["id"]
    assert gain["expected_revision"] == facts.revision


GAIN = "set_track_gain"
INVALID_PLANS: dict[str, tuple[list[dict[str, Any]], str]] = {
    "unknown tool": ([{"tool": "rm_rf"}], "unknown_tool"),
    "unknown track": (
        [{"tool": GAIN, "arguments": {"track_id": 999, "gain_db": 1}}],
        "unknown_track",
    ),
    "bad arguments": (
        [{"tool": GAIN, "arguments": {"track_id": "T", "gain_db": "loud"}}],
        "invalid_arguments",
    ),
    "unsafe gain": (
        [{"tool": GAIN, "arguments": {"track_id": "T", "gain_db": 20}}],
        "unsafe_value",
    ),
    "path": (
        [{"tool": "analyze_track", "arguments": {"track_id": "T", "note": "../../etc/passwd"}}],
        "unsafe_value",
    ),
    "code": (
        [{"tool": "analyze_track", "arguments": {"track_id": "T", "x": "__import__('os')"}}],
        "unsafe_value",
    ),
    "cycle": (
        [
            {"id": "a", "tool": "analyze_mix", "depends_on": ["b"]},
            {"id": "b", "tool": "analyze_mix", "depends_on": ["a"]},
        ],
        "circular_dependency",
    ),
    "missing dependency": (
        [{"id": "a", "tool": "analyze_mix", "depends_on": ["zz"]}],
        "unknown_dependency",
    ),
    "duplicate id": (
        [{"id": "a", "tool": "analyze_mix"}, {"id": "a", "tool": "analyze_mix"}],
        "duplicate_step_id",
    ),
    "unrequested export": (
        [{"tool": "export_audio", "arguments": {"format": "wav"}}],
        "export_not_requested",
    ),
}


@pytest.mark.parametrize(("steps", "code"), INVALID_PLANS.values(), ids=INVALID_PLANS.keys())
def test_invalid_plans_are_rejected(
    studio: dict[str, Any], steps: list[dict[str, Any]], code: str
) -> None:
    facts = facts_for(studio)
    vocals = studio["tracks"]["Vocals"]["id"]
    for step in steps:
        args = step.setdefault("arguments", {})
        if args.get("track_id") == "T":
            args["track_id"] = vocals
    plan = make_plan(facts, steps)
    report = PlanValidator(REGISTRY).validate(plan, facts, "automatic_preview").report
    assert not report.valid
    assert code in codes(report), report.issues


def test_stale_revision_and_foreign_project_are_rejected(studio: dict[str, Any]) -> None:
    facts = facts_for(studio)
    validator = PlanValidator(REGISTRY)
    stale = make_plan(facts, [{"tool": "analyze_mix"}], expected_revision=facts.revision - 1)
    assert "stale_revision" in codes(validator.validate(stale, facts, "automatic_preview").report)
    foreign = make_plan(facts, [{"tool": "analyze_mix"}], project_id="someone-else")
    assert "forbidden_project" in codes(
        validator.validate(foreign, facts, "automatic_preview").report
    )


def test_too_many_steps(studio: dict[str, Any]) -> None:
    facts = facts_for(studio)
    plan = make_plan(facts, [{"tool": "analyze_mix", "id": f"s{i}"} for i in range(21)])
    report = PlanValidator(REGISTRY).validate(plan, facts, "automatic_preview").report
    assert "too_many_steps" in codes(report)


def test_approval_rules() -> None:
    def risk(tool: str) -> Any:
        spec = REGISTRY.get(tool)
        return tool_risk(tool, read_only=spec.read_only, destructive=spec.destructive)

    assert needs_approval("review", risk("set_track_gain"), export_requested=False)
    assert not needs_approval("automatic_preview", risk("set_track_gain"), export_requested=False)
    assert needs_approval("automatic_preview", risk("export_audio"), export_requested=False)
    assert not needs_approval("automatic_preview", risk("export_audio"), export_requested=True)
    assert not needs_approval("review", risk("analyze_mix"), export_requested=False)


# State machine


def test_state_machine_refuses_skipping_validation() -> None:
    check_transition(S.PLANNING, S.VALIDATING)
    check_transition(S.AWAITING_APPROVAL, S.VALIDATING)
    with pytest.raises(InvalidTransitionError):
        check_transition(S.PLANNING, S.EXECUTING)
    with pytest.raises(InvalidTransitionError):
        check_transition(S.AWAITING_APPROVAL, S.EXECUTING)
    with pytest.raises(InvalidTransitionError):
        check_transition(S.COMPLETED, S.PLANNING)


# Resources


def pressured(level: str) -> MemoryStatus:
    return replace(calm_memory(), pressure=level, available_mb=200.0)  # type: ignore[arg-type]


def test_slots_limit_concurrency_and_release_on_errors() -> None:
    manager = ResourceManager(ResourceLimits(max_local_inference_jobs=1), probe=calm_memory)
    token = CancelToken()
    deadline = time.monotonic() + 5
    with pytest.raises(RuntimeError), manager.slot("inference", token, deadline):
        assert manager.status()["active"]["inference"] == 1
        raise RuntimeError("boom")
    assert manager.status()["active"]["inference"] == 0

    held = threading.Event()
    release = threading.Event()

    def hold() -> None:
        with manager.slot("inference", CancelToken(), time.monotonic() + 5):
            held.set()
            release.wait(5)

    thread = threading.Thread(target=hold)
    thread.start()
    held.wait(5)
    with (
        pytest.raises(ResourceUnavailableError) as error,
        manager.slot("inference", token, time.monotonic() + 0.3),
    ):
        pass
    assert error.value.code == "resource_timeout"
    release.set()
    thread.join(5)


def test_exclusive_heavy_stages_serialize_inference_and_dsp() -> None:
    manager = ResourceManager(
        ResourceLimits(max_local_inference_jobs=1, max_audio_processing_jobs=1),
        probe=calm_memory,
    )
    messages: list[str] = []
    with (
        manager.slot("inference", CancelToken(), time.monotonic() + 5),
        pytest.raises(ResourceUnavailableError),
        manager.slot("dsp", CancelToken(), time.monotonic() + 0.3, messages.append),
    ):
        pass
    assert any("one at a time" in m for m in messages)


def test_sustained_pressure_defers_and_cancel_stops_waiting() -> None:
    manager = ResourceManager(probe=lambda: pressured("critical"))
    for _ in range(5):
        manager.memory()
    assert manager.sustained_pressure()
    token = CancelToken()
    messages: list[str] = []
    threading.Timer(0.3, token.cancel).start()
    with (
        pytest.raises(ResourceUnavailableError) as error,
        manager.slot("dsp", token, time.monotonic() + 10, messages.append),
    ):
        pass
    assert error.value.code == "cancelled"
    assert any("memory pressure" in m for m in messages)


def test_configure_waits_until_idle() -> None:
    manager = ResourceManager(probe=calm_memory)
    with manager.slot("dsp", CancelToken(), time.monotonic() + 5):
        assert manager.configure(ResourceLimits(max_audio_processing_jobs=3)) is False
    assert manager.configure(ResourceLimits(max_audio_processing_jobs=3)) is True
    assert manager.status()["limits"]["max_audio_processing_jobs"] == 3


def test_profiles_fit_an_8_gb_machine() -> None:
    low = PROFILES["low_memory"]
    assert low.max_local_inference_jobs == 1
    assert low.exclusive_heavy_stages is True
    assert low.context_window <= 4096


# Scheduler


def test_scheduler_runs_by_priority_and_cancels_queued_jobs() -> None:
    scheduler = ExecutionScheduler(workers=1)
    order: list[str] = []
    gate = threading.Event()
    blocking = threading.Event()

    def blocker(token: CancelToken) -> None:
        blocking.set()
        gate.wait(5)

    try:
        scheduler.submit("blocker", blocker)
        # The queue is ordered only among waiting jobs, so wait until the worker is taken.
        assert blocking.wait(5)
        scheduler.submit("low", lambda token: order.append("low"), "low")
        scheduler.submit("high", lambda token: order.append("high"), "high")
        scheduler.submit("gone", lambda token: order.append("gone"), "normal")
        assert scheduler.queue_position("high") == 1
        assert scheduler.cancel("gone") == "dequeued"
        gate.set()
        for job in ("blocker", "low", "high"):
            assert scheduler.wait(job, 5)
        assert order == ["high", "low"]
        assert scheduler.cancel("high") == "unknown"
    finally:
        scheduler.shutdown()


def test_scheduler_signals_a_running_job() -> None:
    scheduler = ExecutionScheduler(workers=1)
    started = threading.Event()
    seen: list[bool] = []

    def job(token: CancelToken) -> None:
        started.set()
        seen.append(token.wait(5))

    try:
        scheduler.submit("run", job)
        started.wait(5)
        assert scheduler.cancel("run") == "signalled"
        assert scheduler.wait("run", 5)
        assert seen == [True]
    finally:
        scheduler.shutdown()


# Plan parsing and context


def test_parse_draft_handles_think_blocks_fences_and_strict_arguments() -> None:
    text = (
        "<think>hidden reasoning</think>```json\n"
        '{"objective": "x", "summary": "", "steps": [{"id": "s1", "tool": "analyze_mix", '
        '"arguments_json": "{\\"start_seconds\\": 0}", "depends_on": [], "purpose": "m"}]}\n```'
    )
    draft = parse_draft(text)
    assert draft.steps[0].arguments == {"start_seconds": 0}
    with pytest.raises(PlanParseError):
        parse_draft("no json here")
    with pytest.raises(PlanParseError):
        parse_draft('{"steps": []}')


def test_strict_schema_closes_every_object() -> None:
    schema = draft_schema(["analyze_mix"], 5, strict=True)

    def check(node: Any) -> None:
        if isinstance(node, dict):
            if node.get("type") == "object":
                assert node.get("additionalProperties") is False
                assert set(node.get("required", [])) == set(node.get("properties", {}))
            for value in node.values():
                check(value)
        elif isinstance(node, list):
            for value in node:
                check(value)

    check(schema)


def test_context_builder_compresses_to_fit(studio: dict[str, Any]) -> None:
    facts = facts_for(studio)
    request = ContextRequest(
        request="Balance the mix",
        facts=facts,
        classification=task(),
        analysis=[],
        tools=list(REGISTRY.specs()),
        rules=["rule"],
        feedback=["x" * 4000],
    )
    builder = ContextBuilder()
    roomy = builder.build(request, 20_000)
    assert roomy.compression == 0
    budget = roomy.tokens - 200
    tight = builder.build(request, budget)
    assert tight.tokens <= budget
    assert tight.compression > roomy.compression
    with pytest.raises(ContextBudgetExceededError):
        builder.build(request, 50)
    assert "originals" not in tight.text
