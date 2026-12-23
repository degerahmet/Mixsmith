"""The execution component: runs validated plan steps through the shared tool registry.

It needs no model. For every tool call it:

- checks cancellation, the deadline, and the tool-call budget;
- scopes the call to the execution's project (``ProjectScope.only``), so a step can never
  reach another project even if validation were bypassed;
- passes the revision it last saw on every change, and takes the new one from the
  result: if anyone else changed the session meanwhile, the change is refused with a
  conflict instead of overwriting their edit;
- holds a heavy-audio slot from the ``ResourceManager`` around analysis, renders, and
  exports, and polls renders so cancellation does not wait for a long render;
- reuses read-only results within the same revision (no repeated analysis), and refuses
  an identical session change twice (no duplicate mutations);
- records a compact result and a readable summary, and emits tool and render events.

Original audio is never touched: every tool reads ``originals/`` and writes only the
database, ``previews/``, or ``exports/``.
"""

import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.agents.base import CancelToken
from app.agents.policies import HEAVY_TOOLS, changes_session
from app.agents.resources import ResourceManager, ResourceUnavailableError
from app.agents.schemas import PlanStep, StepError, StepResult
from app.agents.validator import operation_signature
from app.services import history
from app.tools.registry import ProjectScope, ToolCallError, ToolContext, ToolRegistry

logger = logging.getLogger(__name__)

RENDER_TOOLS = frozenset({"render_preview", "export_audio"})
RENDER_POLL_SECONDS = 1.0

Emit = Callable[..., None]


class ExecutionCancelledError(Exception):
    pass


class ExecutionLimitError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class RunContext:
    execution_id: str
    project_id: str
    session_id: int
    token: CancelToken
    deadline: float
    max_tool_calls: int
    revision: int
    emit: Emit = lambda *args, **kwargs: None
    tool_calls: int = 0
    read_cache: dict[str, StepResult] = field(default_factory=dict)
    executed_operations: set[str] = field(default_factory=set)
    failed_operations: set[str] = field(default_factory=set)
    # Called before the first session change (the orchestrator snapshots the session).
    before_first_change: Callable[[], None] | None = None
    changed: bool = False
    # Why the session is being changed, for the version history (the plan's summary).
    explanation: str | None = None

    def check(self) -> None:
        if self.token.cancelled:
            raise ExecutionCancelledError()
        if time.monotonic() >= self.deadline:
            raise ExecutionLimitError(
                "timeout", "The execution reached its time limit (AGENT_TIMEOUT_SECONDS)"
            )


def _r(value: Any, digits: int = 2) -> Any:
    return round(value, digits) if isinstance(value, float) else value


def analysis_metrics(report: dict[str, Any] | None) -> dict[str, Any]:
    """The handful of numbers worth keeping from an ``AnalysisReport``."""
    if not report:
        return {}
    loud = report.get("loudness", {})
    levels = report.get("levels", {})
    clip = report.get("clipping", {})
    stereo = report.get("stereo", {})
    spectrum = report.get("spectrum", {})
    silence = report.get("silence", {})
    return {
        "duration_seconds": _r(report.get("duration_seconds")),
        "integrated_lufs": _r(loud.get("integrated_lufs")),
        "loudness_range_lu": _r(loud.get("loudness_range_lu")),
        "max_short_term_lufs": _r(loud.get("max_short_term_lufs")),
        "true_peak_dbtp": _r(levels.get("true_peak_dbtp")),
        "sample_peak_dbfs": _r(levels.get("sample_peak_dbfs")),
        "rms_dbfs": _r(levels.get("rms_dbfs")),
        "crest_factor_db": _r(levels.get("crest_factor_db")),
        "plr_db": _r(levels.get("plr_db")),
        "clipping": bool(clip.get("has_clipping")),
        "clipped_samples": clip.get("clipped_samples"),
        "intersample_overs": clip.get("intersample_overs"),
        "correlation": _r(stereo.get("correlation")),
        "min_window_correlation": _r(stereo.get("min_window_correlation")),
        "side_to_mid_db": _r(stereo.get("side_to_mid_db")),
        "is_mono": stereo.get("is_mono"),
        "spectral_centroid_hz": _r(spectrum.get("centroid_hz"), 0),
        "spectral_tilt_db_per_octave": _r(spectrum.get("tilt_db_per_octave")),
        "energy_distribution": {
            k: _r(v, 3) for k, v in (spectrum.get("energy_distribution") or {}).items()
        },
        "silent_ratio": _r(silence.get("silent_ratio")),
    }


def compact_result(tool: str, data: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """A small copy of a tool result and a one-line summary of it."""
    if tool in ("analyze_track", "analyze_mix", "analyze_reference"):
        metrics = analysis_metrics(data.get("analysis"))
        target = (
            f"track {data['track_id']}"
            if "track_id" in data
            else data.get("file_name") or f"session {data.get('session_id')}"
        )
        text = (
            f"{target}: {metrics.get('integrated_lufs')} LUFS integrated, true peak "
            f"{metrics.get('true_peak_dbtp')} dBTP, crest {metrics.get('crest_factor_db')} dB, "
            f"{'clipping found' if metrics.get('clipping') else 'no clipping'}"
        )
        return {"scope": target, "revision": data.get("revision"), **metrics}, text
    if tool == "analyze_structure":
        tempo, key = data.get("tempo") or {}, data.get("key") or {}
        compact = {k: data.get(k) for k in ("tempo", "key", "sections")}
        return compact, (
            f"about {tempo.get('bpm')} BPM, probably {key.get('name')}, "
            f"{len(data.get('sections') or [])} section(s)"
        )
    if tool == "detect_frequency_masking":
        pairs = (data.get("masking") or {}).get("pairs", [])
        top = [
            {
                "a": p.get("name_a"),
                "b": p.get("name_b"),
                "track_a": p.get("track_a"),
                "track_b": p.get("track_b"),
                "score": _r(p.get("score")),
                "bands_hz": [_r(b.get("center_hz"), 0) for b in p.get("bands", [])[:6]],
            }
            for p in pairs[:6]
        ]
        text = f"{len(pairs)} masking pair(s)" + (
            f"; strongest {top[0]['a']} / {top[0]['b']} ({top[0]['score']})" if top else ""
        )
        return {"pairs": top, "pair_count": len(pairs), "revision": data.get("revision")}, text
    if tool == "get_mastering_metrics":
        metrics = {k: _r(v) for k, v in (data.get("metrics") or {}).items()}
        text = (
            f"{metrics.get('integrated_lufs')} LUFS against a target of "
            f"{metrics.get('target_lufs')}; true peak {metrics.get('true_peak_dbtp')} dBTP "
            f"(ceiling {metrics.get('true_peak_ceiling_db')})"
        )
        return metrics, text
    if tool == "compare_audio_versions":
        comparison = data.get("comparison") or {}
        deltas = {k: _r(v.get("delta")) for k, v in (comparison.get("metrics") or {}).items()}
        notes = list(comparison.get("notes") or [])[:5]
        return {"deltas": deltas, "notes": notes}, "; ".join(notes) or "Compared"
    if "track" in data and "revision" in data and "effect" not in data:
        track = data["track"]
        compact = {
            "revision": data["revision"],
            "track_id": track.get("id"),
            "name": track.get("name"),
            "gain_db": track.get("gain_db"),
            "pan": track.get("pan"),
            "mute": track.get("mute"),
            "solo": track.get("solo"),
        }
        text = (
            f"{track.get('name')}: gain {track.get('gain_db'):+g} dB, pan {track.get('pan'):+.2f}"
            f"{', muted' if track.get('mute') else ''}{', soloed' if track.get('solo') else ''}"
        )
        return compact, text
    if tool == "set_section_level":
        ids = [track["id"] for track in data.get("tracks", [])]
        kept = ("revision", "start_seconds", "end_seconds", "gain_db")
        compact = {**{k: data.get(k) for k in kept}, "track_ids": ids}
        return compact, (
            f"{len(ids)} track(s) {data.get('gain_db'):+g} dB from "
            f"{data.get('start_seconds'):.1f} to {data.get('end_seconds'):.1f} s"
        )
    if "bus" in data and "track_ids" in data:
        bus = data["bus"]
        compact = {
            "revision": data.get("revision"),
            "action": data.get("action"),
            "bus_id": bus.get("id"),
            "name": bus.get("name"),
            "gain_db": bus.get("gain_db"),
            "mute": bus.get("mute"),
            "track_ids": data["track_ids"],
        }
        return compact, f"{str(data.get('action')).capitalize()} bus {bus.get('name')}"
    if "effect" in data and "chain" in data:
        effect = data["effect"]
        where = {
            "track": f"track {data.get('track_id')}",
            "bus": f"bus {data.get('bus_id')}",
        }.get(str(data.get("target")), "the master bus")
        compact = {
            "revision": data.get("revision"),
            "target": data.get("target"),
            "track_id": data.get("track_id"),
            **({"bus_id": data["bus_id"]} if data.get("bus_id") else {}),
            "index": data.get("index"),
            "action": data.get("action"),
            "effect": effect,
            "chain": [e.get("type") for e in data.get("chain", [])],
        }
        return compact, f"{str(data.get('action')).capitalize()} {effect.get('type')} on {where}"
    if "render" in data:
        render = data["render"]
        metrics = analysis_metrics(data.get("analysis"))
        compact = {
            "render_id": render.get("id"),
            "kind": render.get("kind"),
            "status": render.get("status"),
            "file": render.get("file"),
            "session_revision": render.get("session_revision"),
            "error": render.get("error"),
            **({"analysis": metrics} if metrics else {}),
        }
        status = render.get("status")
        text = f"{str(render.get('kind')).capitalize()} {status}" + (
            f": {render.get('file')}" if render.get("file") else ""
        )
        return compact, text
    text = json.dumps(data, default=str)
    return {"result": text[:500]}, text[:200]


class PlanExecutor:
    def __init__(
        self,
        registry: ToolRegistry,
        session_factory: Callable[[], Session],
        resources: ResourceManager,
    ) -> None:
        self.registry = registry
        self.session_factory = session_factory
        self.resources = resources

    def _tool_context(self, ctx: RunContext) -> ToolContext:
        return ToolContext(
            session_factory=self.session_factory, scope=ProjectScope.only(ctx.project_id)
        )

    def call(
        self,
        ctx: RunContext,
        tool: str,
        arguments: dict[str, Any],
        *,
        step_id: str | None = None,
        purpose: str | None = None,
    ) -> StepResult:
        """Run one tool call under the execution's policy. Raises only for cancellation and
        limits; tool failures come back as a failed ``StepResult``."""
        ctx.check()
        spec = self.registry.get(tool)
        mutating = changes_session(tool, read_only=spec.read_only)
        args = dict(arguments)
        args["project_id"] = ctx.project_id
        fields = spec.input_model.model_fields
        if "expected_revision" in fields and (mutating or tool in RENDER_TOOLS):
            args["expected_revision"] = ctx.revision
        step_id = step_id or tool
        signature = operation_signature(tool, args)
        cache_key = f"{signature}@{ctx.revision}"

        if spec.read_only and cache_key in ctx.read_cache:
            cached = ctx.read_cache[cache_key]
            return cached.model_copy(update={"step_id": step_id, "cached": True})
        if mutating and signature in ctx.executed_operations:
            return StepResult(
                step_id=step_id,
                tool=tool,
                status="skipped",
                arguments=args,
                changes_session=True,
                summary="Skipped: the same change was already made in this execution",
                error=StepError(code="duplicate_operation", message="Already applied"),
            )
        if ctx.tool_calls >= ctx.max_tool_calls:
            raise ExecutionLimitError(
                "tool_call_limit",
                f"The execution reached its limit of {ctx.max_tool_calls} tool calls",
            )
        if mutating and not ctx.changed and ctx.before_first_change is not None:
            ctx.before_first_change()
        ctx.tool_calls += 1
        started_at = datetime.now(UTC)
        started = time.monotonic()
        ctx.emit(
            "agent.tool.started",
            f"Running {tool}" + (f": {purpose}" if purpose else ""),
            tool=tool,
            data={"step_id": step_id, "arguments": args},
        )
        if tool in RENDER_TOOLS:
            ctx.emit("agent.render.started", f"Rendering ({tool})", tool=tool)
        revision_before = ctx.revision
        try:
            if tool in HEAVY_TOOLS:
                with self.resources.slot(
                    "dsp",
                    ctx.token,
                    ctx.deadline,
                    on_wait=lambda msg: ctx.emit("agent.resources.waiting", msg, tool=tool),
                ):
                    data = self._invoke(ctx, tool, args)
            else:
                with history.source(
                    execution_id=ctx.execution_id, explanation=ctx.explanation or purpose
                ):
                    data = self._invoke(ctx, tool, args)
        except ResourceUnavailableError as exc:
            if exc.code == "cancelled":
                raise ExecutionCancelledError() from exc
            raise ExecutionLimitError(exc.code, exc.message) from exc
        except ToolCallError as exc:
            duration = (time.monotonic() - started) * 1000
            if mutating:
                ctx.failed_operations.add(signature)
            result = StepResult(
                step_id=step_id,
                tool=tool,
                status="failed",
                arguments=args,
                changes_session=mutating,
                revision_before=revision_before,
                summary=f"{tool} failed: {exc.message}",
                error=StepError(code=exc.code, message=exc.message),
                started_at=started_at,
                duration_ms=duration,
            )
            ctx.emit(
                "agent.tool.failed",
                result.summary,
                tool=tool,
                duration_ms=duration,
                data={"step_id": step_id, "error": exc.to_dict()},
            )
            return result

        duration = (time.monotonic() - started) * 1000
        compact, text = compact_result(tool, data)
        if mutating:
            ctx.changed = True
            ctx.executed_operations.add(signature)
            new_revision = data.get("revision")
            if isinstance(new_revision, int):
                ctx.revision = new_revision
        failed_render = tool in RENDER_TOOLS and compact.get("status") != "done"
        result = StepResult(
            step_id=step_id,
            tool=tool,
            status="failed" if failed_render else "completed",
            arguments=args,
            changes_session=mutating,
            revision_before=revision_before,
            revision_after=ctx.revision,
            summary=text,
            result=compact,
            error=StepError(
                code="render_failed", message=str(compact.get("error") or "Render failed")
            )
            if failed_render
            else None,
            started_at=started_at,
            duration_ms=duration,
        )
        if spec.read_only:
            ctx.read_cache[cache_key] = result
        if tool in RENDER_TOOLS:
            ctx.emit(
                "agent.render.completed",
                text,
                tool=tool,
                duration_ms=duration,
                data={"render_id": compact.get("render_id"), "status": compact.get("status")},
            )
        ctx.emit(
            "agent.tool.failed" if failed_render else "agent.tool.completed",
            text,
            tool=tool,
            duration_ms=duration,
            data={"step_id": step_id, "result": compact},
        )
        return result

    def _invoke(self, ctx: RunContext, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        tool_ctx = self._tool_context(ctx)
        if tool in RENDER_TOOLS:
            # Queue without waiting, then poll, so cancellation is noticed within a second.
            queued = self.registry.invoke(tool, {**args, "wait_seconds": 0.0}, tool_ctx)
            data = _dump(queued)
            render_id = data["render"]["id"]
            while not data.get("finished"):
                if ctx.token.cancelled:
                    raise ExecutionCancelledError()
                if time.monotonic() >= ctx.deadline:
                    raise ExecutionLimitError("timeout", "The render did not finish in time")
                polled = self.registry.invoke(
                    "get_render",
                    {
                        "project_id": ctx.project_id,
                        "render_id": render_id,
                        "wait_seconds": RENDER_POLL_SECONDS,
                    },
                    tool_ctx,
                )
                data = _dump(polled)
            return data
        return _dump(self.registry.invoke(tool, args, tool_ctx))

    def run(self, ctx: RunContext, steps: list[PlanStep], results: list[StepResult]) -> None:
        """Run steps in the given (validated) order, appending to ``results`` as they
        finish so a cancelled or failed run still leaves a record of what happened.

        A failed step skips the steps that depend on it. A failed session change stops
        the plan: later changes assumed it worked.
        """
        status: dict[str, str] = {}
        stop_reason: str | None = None
        for step in steps:
            if stop_reason is not None:
                results.append(_skipped(step, "stopped", stop_reason))
                status[step.id] = "skipped"
                continue
            failed_deps = [d for d in step.depends_on if status.get(d) != "completed"]
            if failed_deps:
                results.append(
                    _skipped(
                        step,
                        "dependency_failed",
                        f"Skipped: {', '.join(failed_deps)} did not complete",
                    )
                )
                status[step.id] = "skipped"
                continue
            result = self.call(
                ctx, step.tool, step.arguments, step_id=step.id, purpose=step.purpose
            )
            results.append(result)
            status[step.id] = result.status
            if result.status == "failed" and result.changes_session:
                stop_reason = f"Skipped: {step.id} ({step.tool}) failed"


def _dump(model: BaseModel) -> dict[str, Any]:
    data: dict[str, Any] = model.model_dump(mode="json")
    return data


def _skipped(step: PlanStep, code: str, message: str) -> StepResult:
    return StepResult(
        step_id=step.id,
        tool=step.tool,
        status="skipped",
        arguments=step.arguments,
        summary=message,
        error=StepError(code=code, message=message),
    )
