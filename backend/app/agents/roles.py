"""The logical agent roles. They share the orchestrator's infrastructure; none of them is
a separately running model.

- ``AnalysisRole`` picks the measurements a request needs, takes them with the existing
  analysis tools (through the executor, so limits and slots apply), and turns the
  reports into compact summaries with technical issues flagged.
- ``MixingRole`` and ``MasteringRole`` hold what differs per task when a model plans:
  instructions, the tools it may use, and default technical targets.
- ``EvaluationRole`` compares measurements before and after the changes and reports
  regressions and missed targets. It never claims a subjective improvement.

The supervisor (``app.agents.orchestrator``) decides which role runs when.
"""

from dataclasses import dataclass
from typing import Any

from app.agents.context import SessionFacts
from app.agents.executor import PlanExecutor, RunContext
from app.agents.schemas import (
    AnalysisSummary,
    EvaluationCheck,
    EvaluationReport,
    ExpectedOutcome,
    StepResult,
    TaskCategory,
    TaskClassification,
    ValidationRequirements,
)
from app.schemas.project import ProjectSettings

READ_TOOLS = ["analyze_track", "analyze_mix", "detect_frequency_masking", "get_mastering_metrics"]
TRACK_TOOLS = [
    "set_track_gain",
    "set_track_pan",
    "set_track_mute",
    "set_track_solo",
    "apply_eq",
    "apply_compression",
    "apply_highpass",
    "apply_lowpass",
    "apply_reverb",
    "update_effect",
    "remove_effect",
]
MASTER_TOOLS = [
    "apply_eq",
    "apply_compression",
    "apply_limiter",
    "update_effect",
    "remove_effect",
]


# Analysis


@dataclass(frozen=True)
class Measurement:
    tool: str
    arguments: dict[str, Any]
    scope: str
    label: str


class AnalysisRole:
    name = "analysis"

    def required(
        self,
        request: str,
        facts: SessionFacts,
        track_ids: list[int],
        window_seconds: float,
        *,
        wants_masking: bool,
    ) -> list[Measurement]:
        """The measurements to take before planning: the mix over the analysis window,
        each named track, and masking when the request is about it."""
        if not facts.audible_tracks:
            return []
        duration = min(window_seconds, max(facts.duration_seconds, 0.1))
        out = [
            Measurement(
                "analyze_mix",
                {
                    "session_id": facts.session_id,
                    "start_seconds": 0.0,
                    "duration_seconds": duration,
                },
                "mix",
                f"Mix, first {duration:g} s",
            )
        ]
        for track_id in track_ids[:4]:
            track = facts.track(track_id)
            if track is not None:
                out.append(
                    Measurement(
                        "analyze_track",
                        {"track_id": track_id},
                        f"track:{track_id}",
                        track.name,
                    )
                )
        if wants_masking and len(facts.audible_tracks) >= 2:
            out.append(
                Measurement(
                    "detect_frequency_masking",
                    {"session_id": facts.session_id},
                    "masking",
                    "Frequency masking between audible tracks",
                )
            )
        return out

    def collect(
        self, executor: PlanExecutor, ctx: RunContext, measurements: list[Measurement]
    ) -> list[tuple[Measurement, StepResult]]:
        return [
            (
                m,
                executor.call(
                    ctx, m.tool, m.arguments, step_id=f"analysis:{m.scope}", purpose=m.label
                ),
            )
            for m in measurements
        ]

    def summarize(
        self, results: list[tuple[Measurement, StepResult]], settings: ProjectSettings
    ) -> list[AnalysisSummary]:
        summaries = []
        for measurement, result in results:
            if result.status != "completed" or result.result is None:
                continue
            metrics = {
                k: v
                for k, v in result.result.items()
                if k not in ("scope", "revision") and v is not None
            }
            if measurement.tool == "detect_frequency_masking":
                metrics = {
                    "masking_pairs": result.result.get("pair_count"),
                    "strongest": result.result.get("pairs", [])[:4],
                }
            summaries.append(
                AnalysisSummary(
                    scope=measurement.scope,
                    label=measurement.label,
                    metrics=metrics,
                    issues=self.issues(measurement.scope, metrics, settings),
                )
            )
        return summaries

    @staticmethod
    def issues(scope: str, metrics: dict[str, Any], settings: ProjectSettings) -> list[str]:
        found = []
        if metrics.get("clipping"):
            found.append(f"clipping ({metrics.get('clipped_samples')} samples)")
        peak = metrics.get("true_peak_dbtp")
        if scope == "mix" and isinstance(peak, int | float):  # noqa: SIM102
            if peak > settings.true_peak_ceiling_db:
                found.append(
                    f"true peak {peak:+.1f} dBTP is above the {settings.true_peak_ceiling_db:g} "
                    "dBTP ceiling"
                )
        lufs = metrics.get("integrated_lufs")
        if scope == "mix" and isinstance(lufs, int | float):
            delta = settings.target_lufs - lufs
            if abs(delta) > 3:
                found.append(
                    f"{lufs:.1f} LUFS is {abs(delta):.1f} LU "
                    f"{'below' if delta > 0 else 'above'} the {settings.target_lufs:g} LUFS target"
                )
        correlation = metrics.get("correlation")
        if isinstance(correlation, int | float) and correlation < 0:
            found.append(f"negative stereo correlation ({correlation:.2f}): mono problems likely")
        crest = metrics.get("crest_factor_db")
        if scope == "mix" and isinstance(crest, int | float) and crest < 6:
            found.append(f"low crest factor ({crest:.1f} dB): heavily compressed or limited")
        pairs = metrics.get("masking_pairs")
        if isinstance(pairs, int) and pairs >= 3:
            found.append(f"{pairs} track pairs mask each other")
        return found


# Planning roles


@dataclass(frozen=True)
class PlanningRole:
    name: str
    category: TaskCategory
    instructions: str
    tools: tuple[str, ...]

    def tool_names(self, facts: SessionFacts) -> list[str]:
        names = list(self.tools)
        if facts.references and "analyze_reference" not in names and self.name == "mastering":
            names.append("analyze_reference")
        return names

    def expected(self, settings: ProjectSettings) -> ExpectedOutcome:
        return ExpectedOutcome()


@dataclass(frozen=True)
class MasteringRole(PlanningRole):
    def expected(self, settings: ProjectSettings) -> ExpectedOutcome:
        return ExpectedOutcome(
            target_lufs=settings.target_lufs, max_true_peak_dbtp=settings.true_peak_ceiling_db
        )


MIXING = PlanningRole(
    name="mixing",
    category="mixing",
    instructions=(
        "Role: mixing engineer. Work on track faders, panning, and track effect chains "
        "(EQ, compression, filters, reverb). Consider gain staging, balance between tracks, "
        "frequency masking, and dynamics. Change only what the request is about."
    ),
    tools=tuple([*TRACK_TOOLS, "analyze_track"]),
)
MASTERING = MasteringRole(
    name="mastering",
    category="mastering",
    instructions=(
        'Role: mastering engineer. Work on the master bus chain only (target:"master"): '
        "tonal balance with gentle EQ, glue compression, and a final true-peak limiter. Aim "
        "for the project's loudness target and true-peak ceiling without crushing dynamics. "
        "Put the limiter last."
    ),
    tools=tuple([*MASTER_TOOLS, "get_mastering_metrics"]),
)
EXPLAINER = PlanningRole(
    name="analysis",
    category="explanation",
    instructions=(
        "Role: audio analyst. Explain the measurements in plain language for a musician: "
        "what they mean, which numbers are unusual, and what could be done. Usually no steps "
        "are needed; add read-only measurement steps only if something is missing."
    ),
    tools=tuple(READ_TOOLS),
)


def planning_role(task: TaskClassification) -> PlanningRole:
    if task.category == "mastering":
        return MASTERING
    if task.category in ("explanation", "analysis"):
        return EXPLAINER
    return MIXING


# Evaluation


class EvaluationRole:
    name = "evaluation"

    def evaluate(
        self,
        before: dict[str, Any],
        after: dict[str, Any],
        expected: ExpectedOutcome,
        requirements: ValidationRequirements,
        *,
        loudness_change_intended: bool = False,
    ) -> EvaluationReport:
        checks: list[EvaluationCheck] = []
        regressions: list[str] = []

        def num(source: dict[str, Any], key: str) -> float | None:
            value = source.get(key)
            return float(value) if isinstance(value, int | float) else None

        if requirements.prevent_clipping:
            was, now = bool(before.get("clipping")), bool(after.get("clipping"))
            ok = not now or was
            checks.append(
                EvaluationCheck(
                    name="no_new_clipping",
                    passed=ok,
                    message="No clipping introduced"
                    if ok
                    else f"The change introduced clipping ({after.get('clipped_samples')} samples)",
                    measured=float(after.get("clipped_samples") or 0),
                    limit=0.0,
                )
            )
            if not ok:
                regressions.append("clipping introduced")

        ceiling = (
            expected.max_true_peak_dbtp
            if expected.max_true_peak_dbtp is not None
            else requirements.true_peak_ceiling_dbtp
        )
        peak_after, peak_before = num(after, "true_peak_dbtp"), num(before, "true_peak_dbtp")
        if peak_after is not None:
            over = peak_after > ceiling + 0.05
            got_worse = peak_before is None or peak_after > peak_before + 0.05
            ok = not (over and got_worse)
            checks.append(
                EvaluationCheck(
                    name="true_peak",
                    passed=ok,
                    message=f"True peak {peak_after:+.2f} dBTP "
                    + (
                        f"is within the {ceiling:g} dBTP ceiling"
                        if not over
                        else f"is above the {ceiling:g} dBTP ceiling"
                        + ("" if ok else " and rose with this change")
                    ),
                    measured=peak_after,
                    limit=ceiling,
                )
            )
            if not ok:
                regressions.append("true peak above the ceiling")

        lufs_before, lufs_after = num(before, "integrated_lufs"), num(after, "integrated_lufs")
        if expected.target_lufs is not None and lufs_after is not None:
            off = abs(lufs_after - expected.target_lufs)
            ok = off <= expected.lufs_tolerance_lu
            checks.append(
                EvaluationCheck(
                    name="loudness_target",
                    passed=ok,
                    message=f"{lufs_after:.1f} LUFS, {off:.1f} LU from the "
                    f"{expected.target_lufs:g} LUFS target",
                    measured=lufs_after,
                    limit=expected.target_lufs,
                )
            )
        if lufs_before is not None and lufs_after is not None:
            change = lufs_after - lufs_before
            allowed = (
                expected.max_loudness_change_lu
                if expected.max_loudness_change_lu is not None
                else requirements.max_unexpected_loudness_change_lu
            )
            intended = loudness_change_intended or expected.target_lufs is not None
            ok = intended or abs(change) <= allowed
            checks.append(
                EvaluationCheck(
                    name="loudness_change",
                    passed=ok,
                    message=f"Loudness changed by {change:+.1f} LU"
                    + ("" if ok else f", more than the {allowed:g} LU expected"),
                    measured=change,
                    limit=allowed,
                )
            )
            if not ok:
                regressions.append("unexpected loudness change")

        crest_before, crest_after = num(before, "crest_factor_db"), num(after, "crest_factor_db")
        if crest_before is not None and crest_after is not None:
            drop = crest_before - crest_after
            ok = drop <= requirements.max_crest_factor_drop_db
            checks.append(
                EvaluationCheck(
                    name="dynamics",
                    passed=ok,
                    message=f"Crest factor {crest_before:.1f} → {crest_after:.1f} dB"
                    + ("" if ok else ": dynamic range dropped more than allowed"),
                    measured=drop,
                    limit=requirements.max_crest_factor_drop_db,
                )
            )
            if not ok:
                regressions.append("excessive dynamic range reduction")

        if requirements.preserve_stereo_integrity:
            corr_before, corr_after = num(before, "correlation"), num(after, "correlation")
            if corr_after is not None:
                worse = corr_before is not None and corr_after < corr_before - 0.2
                ok = corr_after >= 0 or (corr_before is not None and corr_before < 0)
                ok = ok and not (worse and corr_after < 0.2)
                checks.append(
                    EvaluationCheck(
                        name="stereo_integrity",
                        passed=ok,
                        message=f"Stereo correlation {corr_after:+.2f}"
                        + ("" if ok else ": mono compatibility got worse"),
                        measured=corr_after,
                        limit=0.0,
                    )
                )
                if not ok:
                    regressions.append("stereo integrity problem")

        passed = all(c.passed for c in checks)
        return EvaluationReport(
            passed=passed,
            checks=checks,
            before=before,
            after=after,
            regressions=regressions,
            recommend_refinement=not passed,
        )
