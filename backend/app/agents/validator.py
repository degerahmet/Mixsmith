"""Plan validation: nothing runs until every step passed.

Checks, for every plan regardless of who wrote it (a fixed rule, Ollama, or Codex):

- size: at most ``max_steps`` steps; unique step ids;
- dependencies: every ``depends_on`` names an earlier-known step, no cycles;
- tools: the tool exists in the registry and is allowed for this task;
- scope: no other project, no other session, only tracks and reference files of this
  session (ids the model invented are refused, not guessed);
- arguments: validated by the tool's own Pydantic model, then by the agent safety
  ranges, which are tighter than the engine's (``policies.SAFE_RANGES``);
- strings: no paths, shell syntax, or code in any argument;
- revision: the plan was made from the session's current revision;
- repeats: no identical session change twice in one plan, and no change that already
  failed in this execution.

The validator also fills in what the executor owns (project id, the plan's session, the
current revision) so a model never has to, and works out which steps need approval
under the current approval mode.
"""

import json
import re
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from app.agents.context import SessionFacts
from app.agents.policies import (
    MAX_GAIN_CHANGE_DB,
    SAFE_RANGES,
    changes_session,
    needs_approval,
    tool_risk,
)
from app.agents.schemas import (
    ApprovalRequirements,
    PlanStep,
    ProcessingPlan,
    ValidationIssue,
    ValidationReport,
)
from app.core.config import ApprovalMode
from app.tools.registry import ToolRegistry, ToolSpec, UnknownToolError, field_errors

# Paths, shell syntax, and code: tool arguments are names, labels, and numbers, never these.
UNSAFE = re.compile(
    r"[/\\]|\.\.|^~|\$\(|`|[;&|<>]|\x00|__\w+__|"
    r"\b(?:import|exec|eval|lambda|subprocess|system|open)\s*\("
)
MAX_STRING = 255
MAX_ARGUMENT_CHARS = 20_000
EFFECT_TOOLS_TARGET = "target"


@dataclass
class PreparedPlan:
    report: ValidationReport
    # Steps with arguments filled in and checked, by id, in run order.
    steps: list[PlanStep] = field(default_factory=list)
    approval: ApprovalRequirements = field(default_factory=ApprovalRequirements)


def operation_signature(tool: str, arguments: dict[str, Any]) -> str:
    """Identity of an operation, without the revision it was made against."""
    args = {k: v for k, v in arguments.items() if k not in ("expected_revision", "wait_seconds")}
    return f"{tool}:{json.dumps(args, sort_keys=True, default=str)}"


def _walk(value: Any, path: str = "") -> list[tuple[str, Any]]:
    out: list[tuple[str, Any]] = []
    if isinstance(value, dict):
        for key, item in value.items():
            out.append((f"{path}.{key}" if path else str(key), item))
            out.extend(_walk(item, f"{path}.{key}" if path else str(key)))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            out.extend(_walk(item, f"{path}[{index}]"))
    return out


def _leaf(path: str) -> str:
    return re.sub(r"\[\d+\]", "", path).rsplit(".", 1)[-1]


def _range_path(path: str) -> str:
    return re.sub(r"\[\d+\]", "", path)


class PlanValidator:
    def __init__(self, registry: ToolRegistry) -> None:
        self.registry = registry

    def validate(
        self,
        plan: ProcessingPlan,
        facts: SessionFacts,
        approval_mode: ApprovalMode,
        *,
        export_requested: bool = False,
        failed_operations: frozenset[str] = frozenset(),
    ) -> PreparedPlan:
        issues: list[ValidationIssue] = []
        constraints = plan.constraints

        if len(plan.steps) > constraints.max_steps:
            issues.append(
                ValidationIssue(
                    code="too_many_steps",
                    message=f"The plan has {len(plan.steps)} steps; at most "
                    f"{constraints.max_steps} are allowed",
                )
            )
        if plan.project_id != facts.project_id:
            issues.append(
                ValidationIssue(code="forbidden_project", message="The plan is for another project")
            )
        if plan.session_id != facts.session_id:
            issues.append(
                ValidationIssue(code="forbidden_session", message="The plan is for another session")
            )
        if plan.expected_revision != facts.revision:
            issues.append(
                ValidationIssue(
                    code="stale_revision",
                    message=f"The plan was made from session revision {plan.expected_revision}, "
                    f"but the session is now at revision {facts.revision}: it changed meanwhile",
                )
            )

        order = self._order(plan.steps, issues)
        prepared: dict[str, PlanStep] = {}
        seen_operations: set[str] = set()
        changing: list[str] = []
        approval_steps: list[str] = []
        allowed = set(constraints.allowed_tools)

        for step in plan.steps:
            try:
                spec = self.registry.get(step.tool)
            except UnknownToolError:
                issues.append(
                    ValidationIssue(
                        code="unknown_tool",
                        message=f"There is no tool named {step.tool!r}",
                        step_id=step.id,
                    )
                )
                continue
            if step.tool not in allowed:
                issues.append(
                    ValidationIssue(
                        code="tool_not_allowed",
                        message=f"{step.tool} is not available for this task",
                        step_id=step.id,
                    )
                )
                continue
            arguments = self._fill(step, spec, plan, facts, issues)
            if arguments is None:
                continue
            try:
                parsed = spec.input_model.model_validate(arguments)
            except ValidationError as exc:
                for error in field_errors(exc):
                    issues.append(
                        ValidationIssue(
                            code="invalid_arguments",
                            message=f"{step.tool}: {error['message']}",
                            step_id=step.id,
                            field=error["field"] or None,
                        )
                    )
                continue
            arguments = parsed.model_dump(mode="json", exclude_unset=True) | {
                k: v for k, v in arguments.items() if k in ("project_id", "expected_revision")
            }
            self._safety(step, arguments, facts, issues)

            risk = tool_risk(step.tool, read_only=spec.read_only, destructive=spec.destructive)
            mutating = changes_session(step.tool, read_only=spec.read_only)
            if approval_mode == "analysis_only" and risk != "read":
                issues.append(
                    ValidationIssue(
                        code="analysis_only",
                        message=f"{step.tool} would change the project; analysis-only mode "
                        "allows measurements only",
                        step_id=step.id,
                        severity="policy",
                    )
                )
            if risk == "output" and not export_requested:
                issues.append(
                    ValidationIssue(
                        code="export_not_requested",
                        message="The plan exports audio, but the request did not ask for an export",
                        step_id=step.id,
                    )
                )
            if mutating:
                changing.append(step.id)
                signature = operation_signature(step.tool, arguments)
                if signature in seen_operations:
                    issues.append(
                        ValidationIssue(
                            code="duplicate_operation",
                            message=f"{step.tool} repeats an identical change made by an "
                            "earlier step",
                            step_id=step.id,
                        )
                    )
                if signature in failed_operations:
                    issues.append(
                        ValidationIssue(
                            code="repeated_failed_operation",
                            message=f"{step.tool} with these arguments already failed in this "
                            "execution",
                            step_id=step.id,
                        )
                    )
                seen_operations.add(signature)
            if needs_approval(approval_mode, risk, export_requested=export_requested):
                approval_steps.append(step.id)
            prepared[step.id] = step.model_copy(update={"arguments": arguments})

        errors = [i for i in issues if i.severity == "error"]
        report = ValidationReport(
            valid=not errors,
            issues=issues,
            checked_revision=facts.revision,
            order=order if not errors else [],
        )
        approval = ApprovalRequirements(
            required=bool(approval_steps) and approval_mode != "analysis_only",
            approval_mode=approval_mode,
            reason=(
                "Review mode: changes wait for your approval"
                if approval_mode == "review"
                else "These steps need your confirmation before they run"
            )
            if approval_steps
            else None,
            session_changing_steps=changing,
            steps_needing_approval=approval_steps,
        )
        ordered = [prepared[i] for i in order if i in prepared] if not errors else []
        return PreparedPlan(report=report, steps=ordered, approval=approval)

    # Checks

    @staticmethod
    def _order(steps: list[PlanStep], issues: list[ValidationIssue]) -> list[str]:
        ids = [s.id for s in steps]
        duplicates = {i for i in ids if ids.count(i) > 1}
        for dup in sorted(duplicates):
            issues.append(
                ValidationIssue(code="duplicate_step_id", message=f"Step id {dup!r} is used twice")
            )
        known = set(ids)
        bad = False
        for step in steps:
            for dep in step.depends_on:
                if dep == step.id:
                    issues.append(
                        ValidationIssue(
                            code="circular_dependency",
                            message=f"{step.id} depends on itself",
                            step_id=step.id,
                        )
                    )
                    bad = True
                elif dep not in known:
                    issues.append(
                        ValidationIssue(
                            code="unknown_dependency",
                            message=f"{step.id} depends on {dep!r}, which is not a step",
                            step_id=step.id,
                        )
                    )
                    bad = True
        if bad or duplicates:
            return []
        # Kahn's algorithm, keeping the written order among ready steps (deterministic).
        remaining = {s.id: set(s.depends_on) for s in steps}
        order: list[str] = []
        while remaining:
            ready = [s.id for s in steps if s.id in remaining and not remaining[s.id]]
            if not ready:
                cycle = sorted(remaining)
                issues.append(
                    ValidationIssue(
                        code="circular_dependency",
                        message=f"Steps {', '.join(cycle)} depend on each other in a cycle",
                    )
                )
                return []
            for step_id in ready:
                order.append(step_id)
                del remaining[step_id]
            for deps in remaining.values():
                deps.difference_update(ready)
        return order

    def _fill(
        self,
        step: PlanStep,
        spec: ToolSpec[Any, Any],
        plan: ProcessingPlan,
        facts: SessionFacts,
        issues: list[ValidationIssue],
    ) -> dict[str, Any] | None:
        arguments = dict(step.arguments)
        if len(json.dumps(arguments, default=str)) > MAX_ARGUMENT_CHARS:
            issues.append(
                ValidationIssue(
                    code="invalid_arguments", message="The arguments are too large", step_id=step.id
                )
            )
            return None
        ok = True
        for path, value in _walk(arguments):
            leaf = _leaf(path)
            if isinstance(value, str) and (len(value) > MAX_STRING or UNSAFE.search(value)):
                issues.append(
                    ValidationIssue(
                        code="unsafe_value",
                        message=f"{path} holds a value that looks like a path or code",
                        step_id=step.id,
                        field=path,
                    )
                )
                ok = False
            if leaf == "project_id" and value != plan.project_id:
                issues.append(
                    ValidationIssue(
                        code="forbidden_project",
                        message="A step refers to another project",
                        step_id=step.id,
                        field=path,
                    )
                )
                ok = False
            elif leaf == "session_id" and value is not None and value != facts.session_id:
                issues.append(
                    ValidationIssue(
                        code="forbidden_session",
                        message=f"A step refers to session {value}; this plan may only use "
                        f"session {facts.session_id}",
                        step_id=step.id,
                        field=path,
                    )
                )
                ok = False
            elif leaf == "track_id" and value is not None and facts.track(value) is None:
                issues.append(
                    ValidationIssue(
                        code="unknown_track",
                        message=f"Track {value} is not a track of this session",
                        step_id=step.id,
                        field=path,
                    )
                )
                ok = False
            elif leaf == "file_name" and value not in facts.references:
                issues.append(
                    ValidationIssue(
                        code="unknown_reference",
                        message=f"{value!r} is not a reference file of this project",
                        step_id=step.id,
                        field=path,
                    )
                )
                ok = False
        if not ok:
            return None

        fields = spec.input_model.model_fields
        if EFFECT_TOOLS_TARGET in arguments and "track_id" in fields and "session_id" in fields:
            target = arguments.pop(EFFECT_TOOLS_TARGET)
            if target == "master":
                arguments["session_id"] = facts.session_id
            elif isinstance(target, int):
                arguments["track_id"] = target
        if "project_id" in fields:
            arguments["project_id"] = plan.project_id
        is_effect_target = "track_id" in fields and "session_id" in fields
        bus_chain = "bus_id" in arguments and "track_id" not in arguments
        needs_session = not is_effect_target or bus_chain
        if "session_id" in fields and "session_id" not in arguments and needs_session:
            arguments["session_id"] = facts.session_id
        if "expected_revision" in fields:
            arguments["expected_revision"] = facts.revision
        return arguments

    @staticmethod
    def _safety(
        step: PlanStep,
        arguments: dict[str, Any],
        facts: SessionFacts,
        issues: list[ValidationIssue],
    ) -> None:
        ranges = SAFE_RANGES.get(step.tool, {})
        for path, value in _walk(arguments):
            key = _range_path(path)
            if key in ranges and isinstance(value, int | float) and not isinstance(value, bool):
                low, high = ranges[key]
                if not low <= value <= high:
                    issues.append(
                        ValidationIssue(
                            code="unsafe_value",
                            message=f"{step.tool}: {key}={value} is outside the range agents "
                            f"may use ({low} to {high})",
                            step_id=step.id,
                            field=path,
                        )
                    )
        if step.tool == "set_track_gain":
            track = facts.track(int(arguments.get("track_id", 0)))
            gain = arguments.get("gain_db")
            if track is not None and isinstance(gain, int | float):
                change = abs(float(gain) - track.gain_db)
                if change > MAX_GAIN_CHANGE_DB:
                    issues.append(
                        ValidationIssue(
                            code="unsafe_value",
                            message=f"set_track_gain would move {track.name} by {change:.1f} dB; "
                            f"agents may change a fader by at most {MAX_GAIN_CHANGE_DB:g} dB "
                            "at once",
                            step_id=step.id,
                            field="gain_db",
                        )
                    )
