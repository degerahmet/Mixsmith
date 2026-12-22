"""Asking a provider for a plan, and reading its answer.

Both providers get the same instructions, the same compact context, and the same plan
schema; only the transport differs (Ollama structured output, or ``codex exec
--output-schema`` with read-only MCP tools). Their answer is parsed defensively (code
fences, stray text, a ``<think>`` block, arguments sent as a JSON string) and validated as
a ``PlanDraft``. Anything else is a ``PlanParseError``, which the orchestrator retries a
bounded number of times and may escalate.
"""

import json
import re
import time
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from app.agents.base import AgentError, AgentProvider, CancelToken, StructuredRequest
from app.agents.config import AssistantConfig
from app.agents.context import ContextBuilder, ContextRequest, PlannerContext, estimate_tokens
from app.agents.resources import ResourceManager, ResourceUnavailableError
from app.agents.schemas import ExecutionProvider, PlanDraft

THINK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


class PlanParseError(Exception):
    """The provider answered, but not with a usable plan."""


@dataclass
class PlanResult:
    draft: PlanDraft
    context: PlannerContext
    model: str | None
    input_tokens: int | None
    output_tokens: int | None
    duration_seconds: float
    raw_chars: int


def draft_schema(tools: list[str], max_steps: int, *, strict: bool) -> dict[str, Any]:
    """JSON schema of a plan draft.

    ``strict`` is for OpenAI structured outputs (Codex): every object closed and every
    property required, so free-form arguments travel as a JSON string.
    """
    tool_schema: dict[str, Any] = {"type": "string"}
    if tools:
        tool_schema["enum"] = tools
    step_props: dict[str, Any] = {
        "id": {"type": "string"},
        "tool": tool_schema,
        "depends_on": {"type": "array", "items": {"type": "string"}},
        "purpose": {"type": "string"},
    }
    if strict:
        step_props["arguments_json"] = {
            "type": "string",
            "description": 'The tool arguments as a JSON object, e.g. {"track_id": 3}',
        }
    else:
        step_props["arguments"] = {"type": "object"}
    nullable_number = {"type": ["number", "null"]}
    expected: dict[str, Any] = {
        "type": "object",
        "properties": {
            "target_lufs": nullable_number,
            "max_true_peak_dbtp": nullable_number,
            "max_loudness_change_lu": nullable_number,
        },
        "required": ["target_lufs", "max_true_peak_dbtp", "max_loudness_change_lu"],
    }
    step: dict[str, Any] = {
        "type": "object",
        "properties": step_props,
        "required": list(step_props),
    }
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "objective": {"type": "string"},
            "summary": {"type": "string"},
            "steps": {"type": "array", "items": step, "maxItems": max_steps if tools else 0},
            "expected": expected,
        },
        "required": ["objective", "summary", "steps", "expected"],
    }
    if strict:
        for obj in (schema, step, expected):
            obj["additionalProperties"] = False
    return schema


def parse_draft(text: str) -> PlanDraft:
    cleaned = THINK.sub("", text).strip()
    fenced = FENCE.search(cleaned)
    if fenced:
        cleaned = fenced.group(1).strip()
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end <= start:
        raise PlanParseError("The answer contains no JSON object")
    try:
        data = json.loads(cleaned[start : end + 1])
    except ValueError as exc:
        raise PlanParseError(f"The answer is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise PlanParseError("The answer is not a JSON object")
    steps = data.get("steps") or []
    if not isinstance(steps, list):
        raise PlanParseError("steps must be a list")
    for index, step in enumerate(steps):
        if not isinstance(step, dict):
            raise PlanParseError(f"Step {index + 1} is not an object")
        raw = step.pop("arguments_json", None)
        if raw is not None and "arguments" not in step:
            try:
                step["arguments"] = json.loads(raw) if isinstance(raw, str) and raw.strip() else {}
            except ValueError as exc:
                raise PlanParseError(f"Step {index + 1}: arguments_json is not JSON") from exc
        if isinstance(step.get("arguments"), str):
            try:
                step["arguments"] = json.loads(step["arguments"])
            except ValueError as exc:
                raise PlanParseError(f"Step {index + 1}: arguments is not a JSON object") from exc
        if not isinstance(step.get("arguments", {}), dict):
            raise PlanParseError(f"Step {index + 1}: arguments must be an object")
        step.setdefault("id", f"step_{index + 1}")
        step["depends_on"] = [str(d) for d in step.get("depends_on") or []]
        if step.get("purpose") == "":
            step["purpose"] = None
    expected = data.get("expected")
    if isinstance(expected, dict):
        data["expected"] = {k: v for k, v in expected.items() if v is not None} or None
    elif expected is not None:
        data["expected"] = None
    try:
        return PlanDraft.model_validate(data)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(p) for p in first["loc"])
        raise PlanParseError(
            f"The plan does not match the schema ({where}: {first['msg']})"
        ) from exc


BASE_RULES = [
    "You cannot hear audio. Base every value on the measurements and the request.",
    "Use only tools listed in context.tools, with their exact argument names and ranges.",
    "Never send project_id or expected_revision: Mixsmith adds them. For an effect on the "
    'master bus, send target:"master" instead of track_id.',
    "Use only track ids from context.tracks. Never invent ids.",
    "Give each step a unique id (step_1, step_2, ...); depends_on lists the earlier step ids "
    "a step needs.",
    "Prefer few, small, reversible moves (EQ and gain within about 6 dB) unless the request "
    "asks for more. No presets: fit each value to this material.",
    "Keep the artistic intent: do not mute, solo, remove effects, or change panning unless "
    "the request asks for it.",
    "Do not export and do not render previews: Mixsmith renders a preview and measures it "
    "after your changes.",
    "If the request only needs an explanation, return no steps and answer in summary.",
    "summary: say what the plan changes and why, in plain language. Never claim it will "
    "sound better; only Mixsmith's measurements and the user's ears can say that.",
]


def system_prompt(role_instructions: str, max_steps: int, provider: ExecutionProvider) -> str:
    lines = [
        "You plan audio mixing and mastering changes for Mixsmith, a local studio.",
        role_instructions,
        f"Answer with one JSON object that matches the schema, with at most {max_steps} steps, "
        "and nothing else.",
    ]
    if provider == "advanced":
        lines.append(
            "You may call read-only mixsmith tools if a measurement you need is missing. You "
            "cannot change the session; Mixsmith validates and applies your plan. Put each "
            "step's arguments in arguments_json as a JSON object string."
        )
    return "\n".join(lines)


class Planner:
    def __init__(self, resources: ResourceManager, builder: ContextBuilder | None = None) -> None:
        self.resources = resources
        self.builder = builder or ContextBuilder()

    def plan(
        self,
        provider: AgentProvider,
        provider_kind: ExecutionProvider,
        config: AssistantConfig,
        model: str | None,
        project_id: str,
        role_instructions: str,
        context_request: ContextRequest,
        *,
        context_tokens: int,
        max_steps: int,
        cancel: CancelToken,
        deadline: float,
        keep_alive: str | None,
        scratch_id: str,
    ) -> PlanResult:
        """One provider call. Raises ``ContextBudgetExceededError``, ``PlanParseError``,
        ``AgentError``, or ``ResourceUnavailableError``."""
        system = system_prompt(role_instructions, max_steps, provider_kind)
        reserved = max(768, context_tokens // 4)
        budget = context_tokens - reserved - estimate_tokens(system)
        context = self.builder.build(context_request, budget)
        tools = context.tools
        schema = draft_schema(tools, max_steps, strict=provider_kind == "advanced")
        remaining = max(10.0, deadline - time.monotonic())
        request = StructuredRequest(
            project_id=project_id,
            system=system,
            prompt="Plan for this request. Context (JSON):\n" + context.text,
            schema=schema,
            schema_name="mixsmith_plan",
            config=config,
            model=model,
            num_ctx=context_tokens if provider_kind == "local" else None,
            max_output_tokens=reserved if provider_kind == "local" else None,
            keep_alive=keep_alive if provider_kind == "local" else None,
            timeout_seconds=remaining,
            read_tools=provider_kind == "advanced",
            scratch_id=scratch_id,
        )
        if provider_kind == "local":
            with self.resources.slot("inference", cancel, deadline):
                response = provider.generate_structured(request, cancel)
        else:
            response = provider.generate_structured(request, cancel)
        draft = parse_draft(response.text)
        return PlanResult(
            draft=draft,
            context=context,
            model=response.model,
            input_tokens=response.input_tokens,
            output_tokens=response.output_tokens,
            duration_seconds=response.duration_seconds,
            raw_chars=len(response.text),
        )


__all__ = [
    "AgentError",
    "PlanParseError",
    "PlanResult",
    "Planner",
    "ResourceUnavailableError",
    "draft_schema",
    "parse_draft",
]
