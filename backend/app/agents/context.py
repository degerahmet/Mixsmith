"""Project facts and the compact, budgeted context a model plans from.

Two parts:

- ``SessionFacts``: a small read of the project, session, tracks, and master bus, taken
  from the database at one revision. Everything the classifier, router, validator, and
  context builder need, without holding a database session.
- ``ContextBuilder``: turns facts, measurements, and the task into a compact JSON prompt
  that fits the provider's context budget. It never sends whole histories or raw
  analysis payloads, and it compresses in fixed steps (less detail on tracks that are
  not involved, then fewer measurements, then shorter effect descriptions) before it
  gives up. The request, ids, rules, and tool signatures are never cut.
"""

import json
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.schemas import AnalysisSummary, TaskClassification
from app.audio.effects import parse_chain
from app.models import AudioSession, Project
from app.schemas.project import ProjectSettings
from app.services import imports, structure
from app.services.preferences import prompt_lines
from app.services.references import list_references
from app.tools.registry import ToolSpec

CHARS_PER_TOKEN = 3.5
MAX_NAME = 80
# Fields the executor fills in itself; models never see or send them.
AUTO_FIELDS = frozenset({"project_id", "expected_revision", "wait_seconds"})


class ContextBudgetExceededError(Exception):
    def __init__(self, tokens: int, budget: int) -> None:
        super().__init__(f"The task needs about {tokens} tokens of context; the budget is {budget}")
        self.tokens = tokens
        self.budget = budget


def estimate_tokens(text: str) -> int:
    return int(len(text) / CHARS_PER_TOKEN) + 1


# Facts


def clean_label(value: str) -> str:
    """A name as one short line without control characters. Names are untrusted input."""
    text = "".join(c if c.isprintable() else " " for c in value)
    text = " ".join(text.split())
    return text if len(text) <= MAX_NAME else text[: MAX_NAME - 3] + "..."


@dataclass(frozen=True)
class TrackFacts:
    id: int
    name: str
    role: str | None
    gain_db: float
    pan: float
    mute: bool
    solo: bool
    effects: tuple[dict[str, Any], ...]
    duration_seconds: float
    start_offset_seconds: float
    channels: int
    output_bus: str | None = None
    sends: tuple[dict[str, Any], ...] = ()
    automation: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class SessionFacts:
    project_id: str
    project_name: str
    settings: ProjectSettings
    session_id: int
    session_name: str
    revision: int
    sample_rate: int
    tracks: tuple[TrackFacts, ...]
    master_gain_db: float
    master_effects: tuple[dict[str, Any], ...]
    # Each bus as stored: id, name, gain_db, mute, effects.
    buses: tuple[dict[str, Any], ...] = ()
    # Tempo, key, and sections, if they were estimated or named before.
    song: dict[str, Any] | None = None
    references: tuple[str, ...] = field(default_factory=tuple)
    # Confirmed lines of the Personal Sound Profile, strongest scope only.
    preferences: tuple[str, ...] = field(default_factory=tuple)
    # For a session that came from a DAW project: the program, and what it left behind.
    imported_from: str | None = None
    not_imported: tuple[str, ...] = field(default_factory=tuple)

    def track(self, track_id: int) -> TrackFacts | None:
        return next((t for t in self.tracks if t.id == track_id), None)

    @property
    def duration_seconds(self) -> float:
        return max((t.start_offset_seconds + t.duration_seconds for t in self.tracks), default=0.0)

    @property
    def audible_tracks(self) -> tuple[TrackFacts, ...]:
        soloed = [t for t in self.tracks if t.solo]
        return tuple(soloed) if soloed else tuple(t for t in self.tracks if not t.mute)


def _song(project: Project, session: AudioSession) -> dict[str, Any] | None:
    estimate = structure.cached(project, session)
    sections = structure.sections(session, estimate)
    if estimate is None and not sections:
        return None
    return {
        "estimated_tempo_bpm": estimate.tempo.bpm if estimate and estimate.tempo else None,
        "estimated_key": estimate.key.name if estimate and estimate.key else None,
        # name: [start, end] in seconds
        "sections": {
            clean_label(s.name): [round(s.start_seconds, 1), round(s.end_seconds, 1)]
            for s in sections
        },
    }


def load_facts(db: Session, project_id: str, session_id: int | None) -> SessionFacts:
    """Read the facts. Raises ``LookupError`` for an unknown project or session."""
    project = db.get(Project, project_id)
    if project is None:
        raise LookupError("Project not found")
    query = select(AudioSession).where(AudioSession.project_id == project_id)
    if session_id is not None:
        query = query.where(AudioSession.id == session_id)
    session = db.scalars(query.order_by(AudioSession.id)).first()
    if session is None:
        raise LookupError("Session not found")
    db.refresh(session)
    try:
        references = tuple(ref.file_name for ref in list_references(project))
    except Exception:
        references = ()
    report = imports.report_of(session)
    is_project = report is not None and report.kind == "project"
    return SessionFacts(
        project_id=project.id,
        project_name=project.name,
        settings=ProjectSettings.model_validate(project.settings or {}),
        session_id=session.id,
        session_name=session.name,
        revision=session.revision,
        sample_rate=session.sample_rate,
        tracks=tuple(
            TrackFacts(
                id=t.id,
                name=t.name,
                role=t.role,
                gain_db=t.gain_db,
                pan=t.pan,
                mute=t.mute,
                solo=t.solo,
                effects=tuple(t.effects or []),
                duration_seconds=t.frames / t.sample_rate if t.sample_rate else 0.0,
                start_offset_seconds=t.start_offset_seconds,
                channels=t.channels,
                output_bus=t.output_bus,
                sends=tuple(t.sends or []),
                automation=tuple(t.automation or []),
            )
            for t in session.tracks
        ),
        master_gain_db=session.master_gain_db,
        master_effects=tuple(session.master_effects or []),
        buses=tuple(session.buses or []),
        song=_song(project, session),
        references=references,
        preferences=tuple(prompt_lines(db, project)),
        imported_from=report.application if report and is_project else None,
        not_imported=tuple(
            f"{finding.track}: {finding.message}" if finding.track else finding.message
            for finding in (report.findings if report and is_project else ())
            if finding.level == "lost"
        ),
    )


def describe_effect(effect: dict[str, Any]) -> str:
    """A short description of one effect, such as ``compressor(-18dB 3:1)``."""
    kind = str(effect.get("type"))
    off = "" if effect.get("enabled", True) else " off"
    if kind == "eq":
        bands = effect.get("bands") or []
        parts = [
            f"{b.get('kind', 'peak')}@{b.get('frequency_hz')}Hz{b.get('gain_db', 0):+g}dB"
            for b in bands
        ]
        return f"eq({', '.join(parts)}){off}"
    if kind == "compressor":
        return f"compressor({effect.get('threshold_db')}dB {effect.get('ratio')}:1){off}"
    if kind == "limiter":
        return f"limiter(ceiling {effect.get('ceiling_db')}dB){off}"
    if kind in ("highpass", "lowpass"):
        return f"{kind}({effect.get('frequency_hz')}Hz){off}"
    if kind == "gain":
        return f"gain({effect.get('gain_db')}dB){off}"
    if kind == "reverb":
        return f"reverb(wet {effect.get('wet_level')}){off}"
    if kind in ("deesser", "gate", "sidechain"):
        return f"{kind}({effect.get('threshold_db')}dB){off}"
    if kind == "delay":
        return f"delay({effect.get('time_ms')}ms wet {effect.get('wet_level')}){off}"
    if kind == "multiband":
        bands = ", ".join(
            f"{band} {effect.get(f'{band}_threshold_db')}dB {effect.get(f'{band}_ratio')}:1 "
            f"{effect.get(f'{band}_gain_db')}dB"
            for band in ("low", "mid", "high")
        )
        return f"multiband({bands}){off}"
    if kind == "chorus":
        return f"chorus(mix {effect.get('mix')}){off}"
    if kind == "stereo_width":
        return f"stereo_width({effect.get('width')}){off}"
    return kind + off


def chain_summary(effects: tuple[dict[str, Any], ...], short: bool = False) -> list[str]:
    try:
        parsed = [e.model_dump() for e in parse_chain(list(effects))]
    except Exception:
        parsed = list(effects)
    return [str(e.get("type")) if short else describe_effect(e) for e in parsed]


def routing_summary(track: TrackFacts) -> dict[str, Any]:
    """Where a track goes when it is not simply the master, and its level changes over time."""
    out: dict[str, Any] = {}
    if track.output_bus is not None:
        out["output_bus"] = track.output_bus
    if track.sends:
        out["sends"] = {send["bus"]: send["level_db"] for send in track.sends}
    if track.automation:
        # Level on top of the fader: [from second, to second, dB]
        out["section_levels"] = [
            [round(c["start_seconds"], 1), round(c["end_seconds"], 1), c["gain_db"]]
            for c in track.automation
        ]
    return out


def bus_summaries(facts: SessionFacts, *, short: bool = False) -> list[dict[str, Any]]:
    return [
        {
            "id": bus["id"],
            "name": clean_label(bus["name"]),
            "gain_db": round(bus["gain_db"], 2),
            **({"mute": True} if bus["mute"] else {}),
            "effects": chain_summary(bus["effects"], short=short),
        }
        for bus in facts.buses
    ]


# Tool signatures


def _type_of(schema: dict[str, Any]) -> str:
    if "enum" in schema:
        return "|".join(json.dumps(v) for v in schema["enum"])
    if "const" in schema:
        return json.dumps(schema["const"])
    if "anyOf" in schema:
        options = [_type_of(s) for s in schema["anyOf"] if s.get("type") != "null"]
        return "|".join(options) or "null"
    kind = schema.get("type", "any")
    if kind == "array":
        return f"[{_type_of(schema.get('items', {}))}]"
    if kind == "object":
        props = schema.get("properties", {})
        if not props:
            return "object"
        return "{" + ", ".join(f"{k}:{_type_of(v)}" for k, v in props.items()) + "}"
    lo, hi = (
        schema.get("minimum", schema.get("exclusiveMinimum")),
        schema.get("maximum", schema.get("exclusiveMaximum")),
    )
    if lo is not None or hi is not None:
        return f"{kind}[{'' if lo is None else lo}..{'' if hi is None else hi}]"
    return str(kind)


def tool_signature(spec: ToolSpec[Any, Any], *, describe: bool = True) -> str:
    """One line per tool, such as ``set_track_gain(track_id:integer[1..], gain_db:...)``.

    Fields the executor fills in (project, revision) are left out. Effect tools accept
    ``target:"master"`` in place of ``session_id`` for the master bus.
    """
    schema = spec.input_schema()
    required = set(schema.get("required", []))
    parts = []
    for name, prop in schema.get("properties", {}).items():
        if name in AUTO_FIELDS:
            continue
        optional = "" if name in required else "?"
        parts.append(f"{name}{optional}:{_type_of(prop)}")
    line = f"{spec.name}({', '.join(parts)})"
    if describe:
        line += f" - {spec.description.split('.')[0].strip()}"
    return line


# Context


@dataclass
class PlannerContext:
    payload: dict[str, Any]
    text: str
    tokens: int
    budget: int
    compression: int
    tools: list[str]
    dropped: list[str] = field(default_factory=list)


@dataclass
class ContextRequest:
    request: str
    facts: SessionFacts
    classification: TaskClassification
    analysis: list[AnalysisSummary]
    tools: list[ToolSpec[Any, Any]]
    rules: list[str]
    # Earlier attempts and why they failed (validation errors, evaluation results).
    feedback: list[str] = field(default_factory=list)
    previous_steps: list[dict[str, Any]] = field(default_factory=list)
    # Confirmed lines of the Personal Sound Profile. The request itself always wins.
    preferences: list[str] = field(default_factory=list)


class ContextBuilder:
    """Builds the planning prompt within a token budget (context window minus the
    system prompt and the reserved output)."""

    MAX_LEVEL = 4

    def build(self, req: ContextRequest, budget_tokens: int) -> PlannerContext:
        last: PlannerContext | None = None
        for level in range(self.MAX_LEVEL + 1):
            payload, dropped = self._payload(req, level)
            text = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
            tokens = estimate_tokens(text)
            last = PlannerContext(
                payload=payload,
                text=text,
                tokens=tokens,
                budget=budget_tokens,
                compression=level,
                tools=[t.name for t in req.tools],
                dropped=dropped,
            )
            if tokens <= budget_tokens:
                return last
        assert last is not None
        raise ContextBudgetExceededError(last.tokens, budget_tokens)

    def _payload(self, req: ContextRequest, level: int) -> tuple[dict[str, Any], list[str]]:
        facts = req.facts
        affected = set(req.classification.affected_track_ids)
        dropped: list[str] = []
        tracks: list[dict[str, Any]] = []
        others: list[int] = []
        for t in facts.tracks:
            involved = not affected or t.id in affected
            if involved or level == 0:
                entry: dict[str, Any] = {
                    "id": t.id,
                    "name": t.name,
                    "role": t.role,
                    "gain_db": round(t.gain_db, 2),
                    "pan": round(t.pan, 2),
                }
                if t.mute:
                    entry["mute"] = True
                if t.solo:
                    entry["solo"] = True
                if t.effects:
                    entry["effects"] = chain_summary(t.effects, short=level >= 4)
                entry |= routing_summary(t)
                tracks.append(entry)
            elif level <= 2:
                tracks.append({"id": t.id, "name": t.name, "role": t.role})
            else:
                others.append(t.id)
        if level >= 1 and affected:
            dropped.append("detail of tracks not involved")
        if others:
            dropped.append(f"{len(others)} tracks not involved")

        analysis = []
        for summary in req.analysis:
            if level >= 2 and summary.scope.startswith("track:"):
                track_id = int(summary.scope.split(":", 1)[1])
                if affected and track_id not in affected:
                    continue
            metrics = summary.metrics
            if level >= 3:
                metrics = {k: v for k, v in metrics.items() if k in KEY_METRICS}
            analysis.append(
                {"scope": summary.scope, "label": summary.label, **metrics}
                | ({"issues": summary.issues} if summary.issues else {})
            )
        if level >= 2:
            dropped.append("measurements of tracks not involved")
        if level >= 3:
            dropped.append("secondary measurements")

        payload: dict[str, Any] = {
            "request": req.request,
            "project": {
                "id": facts.project_id,
                "name": facts.project_name,
                "target_lufs": facts.settings.target_lufs,
                "true_peak_ceiling_db": facts.settings.true_peak_ceiling_db,
            },
            "session": {
                "id": facts.session_id,
                "name": facts.session_name,
                "sample_rate": facts.sample_rate,
                "duration_seconds": round(facts.duration_seconds, 2),
                "master": {
                    "gain_db": round(facts.master_gain_db, 2),
                    "effects": chain_summary(facts.master_effects, short=level >= 4),
                },
            },
            "tracks": tracks,
            "task": {
                "category": req.classification.category,
                "complexity": req.classification.complexity,
                "affected_track_ids": sorted(affected),
            },
            "measurements": analysis,
            "tools": [tool_signature(t, describe=level < 3) for t in req.tools],
            "rules": req.rules,
        }
        if facts.buses:
            payload["session"]["buses"] = bus_summaries(facts, short=level >= 4)
        if others:
            payload["other_track_ids"] = others
        if facts.references:
            payload["reference_files"] = list(facts.references)[:10]
        if req.previous_steps:
            payload["previous_plan"] = req.previous_steps[-12:]
        if req.feedback:
            payload["feedback"] = req.feedback[-6:]
        if req.preferences:
            payload["preferences"] = {
                "apply_unless_request_differs": req.preferences[:10],
            }
        return payload, dropped


# Measurements a model needs most; kept when the context is compressed hardest.
KEY_METRICS = frozenset(
    {
        "integrated_lufs",
        "true_peak_dbtp",
        "crest_factor_db",
        "clipping",
        "correlation",
        "masking_pairs",
        "loudness_range_lu",
    }
)
