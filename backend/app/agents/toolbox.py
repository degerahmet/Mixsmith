"""The guarded tools of one assistant run.

``Toolbox`` stands between a model and the shared tool registry. The Ollama tool loop
calls it in process; for Codex, ``mixsmith-mcp --tools ... --max-calls N`` serves the same
class over stdio. It never adds audio behaviour, only rules:

- only the tools chosen for this message exist, and only for this project;
- at most ``max_calls`` calls;
- a call that failed is not repeated unchanged more than ``MAX_ATTEMPTS`` times, a
  measurement is not repeated at the same revision, and the same effect is not added twice;
- values stay inside the agent safety ranges (``policies.SAFE_RANGES``);
- ``project_id``, ``session_id``, and ``expected_revision`` are filled in when the model
  leaves them out, so small models do not have to copy ids around. The revision is the last
  one this run saw: an edit made by the user meanwhile is reported as a conflict, never
  overwritten;
- heavy audio work takes a slot from the resource manager, and cancellation or the
  deadline stops waiting for it.
"""

import json
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from sqlalchemy.orm import Session

from app.agents.base import CancelToken
from app.agents.policies import (
    HEAVY_TOOLS,
    MASTERING_TOOLS,
    MAX_GAIN_CHANGE_DB,
    SAFE_RANGES,
    changes_session,
)
from app.agents.resources import ResourceManager, ResourceUnavailableError
from app.services import history
from app.tools.registry import ProjectScope, ToolContext, ToolRegistry, ToolSpec

MAX_ATTEMPTS = 3
MAX_IDENTICAL_READS = 2
RENDER_TOOLS = frozenset({"render_preview", "export_audio"})
# Mastering tools that start a background job and report its id until it is finished.
MASTERING_JOBS = frozenset({"create_mastering_session", "render_master_preview", "export_master"})
MASTER_SOURCE_TOOLS = frozenset({"create_mastering_session", "analyze_premaster"})
# Filled in by the toolbox; small models never see them.
HIDDEN_FIELDS = frozenset(
    {"project_id", "expected_revision", "wait_seconds", "refresh", "position", "enabled"}
)
POLL_SECONDS = 0.1

Json = dict[str, Any]


def failure(code: str, message: str, **details: Any) -> Json:
    return {"ok": False, "error": {"code": code, "message": message, **details}}


def signature(name: str, arguments: Mapping[str, Any]) -> str:
    args = {k: v for k, v in arguments.items() if k not in ("expected_revision", "wait_seconds")}
    return f"{name}:{json.dumps(args, sort_keys=True, default=str)}"


def _numbers(value: Any, path: str = "") -> Iterable[tuple[str, float]]:
    """Every number in the arguments with its dotted path; list items share their path."""
    if isinstance(value, Mapping):
        for key, item in value.items():
            yield from _numbers(item, f"{path}.{key}" if path else str(key))
    elif isinstance(value, list):
        for item in value:
            yield from _numbers(item, path)
    elif isinstance(value, int | float) and not isinstance(value, bool):
        yield path, float(value)


EFFECT_TOOL = {
    "eq": "apply_eq",
    "compressor": "apply_compression",
    "limiter": "apply_limiter",
    "reverb": "apply_reverb",
    "saturation": "apply_saturation",
    "stereo_width": "apply_stereo_width",
    "deesser": "apply_deesser",
    "gate": "apply_gate",
    "delay": "apply_delay",
    "chorus": "apply_chorus",
    "multiband": "apply_multiband",
    "sidechain": "apply_sidechain",
}


class Toolbox:
    def __init__(
        self,
        registry: ToolRegistry,
        session_factory: Callable[[], Session],
        *,
        project_id: str,
        session_id: int | None = None,
        allowed: Iterable[str] | None = None,
        max_calls: int | None = None,
        revision: int | None = None,
        resources: ResourceManager | None = None,
        cancel: CancelToken | None = None,
        deadline: float | None = None,
        run_id: str | None = None,
        explanation: str | None = None,
    ) -> None:
        self._full = registry
        # Most important first; the context manager drops from the end.
        self.ordered = tuple(registry.names() if allowed is None else allowed)
        self.registry = registry
        if allowed is not None:
            self.restrict(self.ordered)
        self.context = ToolContext(
            session_factory=session_factory, scope=ProjectScope.only(project_id)
        )
        self.project_id = project_id
        self.session_id = session_id
        self.max_calls = max_calls
        self.revision = revision
        self.resources = resources
        self.cancel = cancel or CancelToken()
        self.deadline = deadline
        # For the version history: which run made a change, and what the user asked for.
        self._origin = {"execution_id": run_id, "explanation": explanation}
        self.calls = 0
        self._failed: dict[str, int] = {}
        self._reads: dict[tuple[str, int | None], int] = {}
        self._added: set[str] = set()
        # MCP clients may send calls in parallel; changes must stay in order.
        self._lock = threading.RLock()

    def restrict(self, names: Iterable[str]) -> None:
        """Offer only these of the run's tools from now on."""
        wanted = set(names) & set(self.ordered)
        self.registry = self._full.subset(lambda spec: spec.name in wanted)

    def names(self) -> set[str]:
        return set(self.registry.names())

    def specs(self) -> list[ToolSpec[Any, Any]]:
        return self.registry.specs()

    @property
    def exhausted(self) -> bool:
        return self.max_calls is not None and self.calls >= self.max_calls

    # Calls

    def refuse(self, code: str, message: str) -> Json:
        """Count a call that cannot even be run (unreadable arguments), so a model cannot
        loop on them past the limit."""
        self.calls += 1
        return failure(code, message)

    def prepare(self, name: str, arguments: Mapping[str, Any] | None) -> Json:
        """The arguments with the fields the model may leave out filled in."""
        args = dict(arguments or {})
        if name not in self.registry.names():
            return args
        spec = self.registry.get(name)
        fields = spec.input_model.model_fields
        if "project_id" in fields:
            args.setdefault("project_id", self.project_id)
        if (
            "session_id" in fields
            and fields["session_id"].is_required()
            and self.session_id is not None
        ):
            args.setdefault("session_id", self.session_id)
        chain_of_bus = args.get("bus_id") and not args.get("track_id")
        if chain_of_bus and "track_id" in fields and "session_id" in fields:
            # Naming a bus is enough: buses belong to the session.
            args.setdefault("session_id", self.session_id)
        # Without a source, mastering means the mix that is open in the studio.
        sources = ("session_id", "render_id", "track_id")
        if name in MASTER_SOURCE_TOOLS and not any(args.get(key) for key in sources):
            args["session_id"] = self.session_id
        if "expected_revision" in fields and args.get("expected_revision") is None:
            if self.revision is None:
                self.revision = self._read_revision()
            if self.revision is not None:
                args["expected_revision"] = self.revision
        return args

    def call(self, name: str, arguments: Mapping[str, Any] | None) -> Json:
        """Run one tool call. Always returns the registry's ``{"ok": ...}`` shape."""
        with self._lock:
            if self.exhausted:
                return failure(
                    "tool_limit",
                    f"The limit of {self.max_calls} tool calls for one message is reached. "
                    "Answer with what you have.",
                )
            self.calls += 1
            if name not in self.registry.names():
                return failure(
                    "unknown_tool",
                    f"There is no tool named {name!r} for this request. Available tools: "
                    f"{', '.join(sorted(self.registry.names()))}",
                )
            args = self.prepare(name, arguments)
            refused = self._refuse(name, args)
            if refused is not None:
                return refused
            with history.source(**self._origin):
                result = self._run(name, args)
            self._remember(name, args, result)
            return result

    def _refuse(self, name: str, args: Json) -> Json | None:
        key = signature(name, args)
        if self._failed.get(key, 0) >= MAX_ATTEMPTS:
            return failure(
                "repeated_call",
                "This exact call already failed several times. Try something else or tell the "
                "user what went wrong.",
            )
        if self._reads.get((key, self.revision), 0) >= MAX_IDENTICAL_READS:
            return failure(
                "repeated_call",
                "You already made this exact call and nothing changed since. Use its result, or "
                "answer the user.",
            )
        if key in self._added:
            return failure(
                "duplicate_change",
                "This exact effect was already added for this message. Use update_effect to "
                "change it.",
            )
        return self._unsafe(name, args)

    def _unsafe(self, name: str, args: Json) -> Json | None:
        checked: Mapping[str, Any] = args
        tool = name
        if name == "update_effect":
            changes = args.get("changes")
            checked = changes if isinstance(changes, Mapping) else {}
            tool = EFFECT_TOOL.get(self._effect_type(args) or "", name)
        ranges = SAFE_RANGES.get(tool, {})
        for path, value in _numbers(checked):
            if path in ranges:
                low, high = ranges[path]
                if not low <= value <= high:
                    return failure(
                        "unsafe_value",
                        f"{path}={value:g} is outside the range an assistant may use "
                        f"({low:g} to {high:g}). The user can set it in the mixer.",
                    )
        faders = {
            "set_track_gain": ("track_id", self._track_gain),
            "update_bus": ("bus_id", self._bus_gain),
        }
        if name in faders and isinstance(args.get("gain_db"), int | float):
            key, read = faders[name]
            now = read(args.get(key))
            if now is not None and abs(float(args["gain_db"]) - now) > MAX_GAIN_CHANGE_DB:
                return failure(
                    "unsafe_value",
                    f"The fader is at {now:g} dB; an assistant may move it by at most "
                    f"{MAX_GAIN_CHANGE_DB:g} dB at once.",
                )
        return None

    def _run(self, name: str, args: Json) -> Json:
        if self.cancel.cancelled:
            return failure("cancelled", "The user stopped this request")
        if name in RENDER_TOOLS:
            return self._render(name, args)
        if name in MASTERING_JOBS:
            return self._mastering_job(name, args)
        if name in HEAVY_TOOLS:
            return self._heavy(name, args)
        return self.registry.call(name, args, self.context)

    def _heavy(self, name: str, args: Json, *, full: bool = False) -> Json:
        """Run audio work on its own thread, so cancel and timeout never wait for DSP.
        The thread keeps its slot until the work really ends."""
        box: list[Json] = []
        done = threading.Event()
        registry = self._full if full else self.registry

        def work() -> None:
            try:
                if self.resources is None:
                    box.append(registry.call(name, args, self.context))
                    return
                deadline = self.deadline or time.monotonic() + 600
                with self.resources.slot("dsp", self.cancel, deadline):
                    box.append(registry.call(name, args, self.context))
            except ResourceUnavailableError as exc:
                box.append(failure("resource_busy", str(exc)))
            finally:
                done.set()

        threading.Thread(target=work, name=f"agent-tool-{name}", daemon=True).start()
        while not done.wait(POLL_SECONDS):
            stopped = self._stopped()
            if stopped is not None:
                return stopped
        return box[0] if box else failure("internal_error", "The tool failed")

    def _render(self, name: str, args: Json) -> Json:
        """Queue a render and follow it, so it can be cancelled while it runs."""
        result = self.registry.call(name, {**args, "wait_seconds": 0}, self.context)
        while result.get("ok") and not result["result"].get("finished"):
            render_id = result["result"]["render"]["id"]
            look = {"project_id": self.project_id, "render_id": render_id}
            stopped = self._stopped()
            if stopped is not None:
                self._full.call("cancel_render", look, self.context)
                return stopped
            result = self._full.call("get_render", {**look, "wait_seconds": 0.5}, self.context)
        return result

    def _mastering_job(self, name: str, args: Json) -> Json:
        """Start a mastering job and follow it, so stopping the request stops the job."""
        result = self.registry.call(name, {**args, "wait_seconds": 0}, self.context)
        while result.get("ok") and not result["result"].get("finished"):
            look = {"project_id": self.project_id, "job_id": result["result"]["job_id"]}
            stopped = self._stopped()
            if stopped is not None:
                self._full.call("cancel_mastering_job", look, self.context)
                return stopped
            result = self._full.call(
                "get_mastering_job", {**look, "wait_seconds": 0.5}, self.context
            )
        return result

    def _stopped(self) -> Json | None:
        if self.cancel.cancelled:
            return failure("cancelled", "The user stopped this request")
        if self.deadline is not None and time.monotonic() >= self.deadline:
            return failure("timeout", "The time limit for this message was reached")
        return None

    def _remember(self, name: str, args: Json, result: Json) -> None:
        key = signature(name, args)
        spec = self.registry.get(name)
        if not result.get("ok"):
            self._failed[key] = self._failed.get(key, 0) + 1
            return
        payload = result.get("result")
        payload = payload if isinstance(payload, dict) else {}
        if changes_session(name, read_only=spec.read_only):
            if isinstance(payload.get("revision"), int):
                self.revision = payload["revision"]
            if name.startswith("apply_"):
                self._added.add(key)
            elif name == "remove_effect":
                # Adding an effect again after removing it is a deliberate choice.
                self._added.clear()
            return
        if name in MASTERING_TOOLS:
            # Mastering state changed without a new mix revision: earlier reads are stale.
            self._reads.clear()
            if name != "render_master_preview":
                return
        # Reading the session shows the model its current revision; a measurement does not
        # show the settings, so it must not hide an edit made by the user.
        if name in ("get_session", "list_tracks") and isinstance(payload.get("revision"), int):
            self.revision = payload["revision"]
        self._reads[(key, self.revision)] = self._reads.get((key, self.revision), 0) + 1

    # Small reads

    def _read_revision(self) -> int | None:
        from app.models import AudioSession

        if self.session_id is None:
            return None
        with self.context.db() as db:
            row = db.get(AudioSession, self.session_id)
            return row.revision if row is not None and row.project_id == self.project_id else None

    def _track(self, db: Session, track_id: Any) -> Any:
        from app.models import Track

        track = db.get(Track, track_id) if isinstance(track_id, int) else None
        if track is None or track.session.project_id != self.project_id:
            return None
        return track

    def _track_gain(self, track_id: Any) -> float | None:
        with self.context.db() as db:
            track = self._track(db, track_id)
            return None if track is None else float(track.gain_db)

    def _bus(self, db: Session, bus_id: Any) -> Json | None:
        from app.models import AudioSession

        session = db.get(AudioSession, self.session_id) if self.session_id is not None else None
        if session is None or session.project_id != self.project_id:
            return None
        return next((bus for bus in session.buses or [] if bus["id"] == bus_id), None)

    def _bus_gain(self, bus_id: Any) -> float | None:
        with self.context.db() as db:
            bus = self._bus(db, bus_id)
            return None if bus is None else float(bus["gain_db"])

    def _effect_type(self, args: Json) -> str | None:
        from app.models import AudioSession

        with self.context.db() as db:
            chain: Any = None
            if args.get("track_id") is not None:
                track = self._track(db, args["track_id"])
                chain = track.effects if track is not None else None
            elif args.get("bus_id") is not None:
                bus = self._bus(db, args["bus_id"])
                chain = bus["effects"] if bus is not None else None
            elif isinstance(args.get("session_id"), int):
                session = db.get(AudioSession, args["session_id"])
                if session is not None and session.project_id == self.project_id:
                    chain = session.master_effects
            index = args.get("index")
            if isinstance(index, int) and chain and 0 <= index < len(chain):
                return str(chain[index].get("type"))
        return None


# Compact schemas for local models


def _compact(node: Any) -> Any:
    if isinstance(node, list):
        return [_compact(item) for item in node]
    if not isinstance(node, dict):
        return node
    options = node.get("anyOf")
    if isinstance(options, list):
        kept = [o for o in options if not (isinstance(o, dict) and o.get("type") == "null")]
        if len(kept) == 1:
            rest = {k: v for k, v in node.items() if k != "anyOf"}
            return _compact({**kept[0], **rest})
    out: Json = {}
    for key, value in node.items():
        if key in ("title", "default", "additionalProperties", "pattern", "minLength"):
            continue
        if key == "properties":
            out[key] = {name: _compact(prop) for name, prop in value.items()}
        elif key == "description":
            out[key] = str(value).split(". ")[0].rstrip(".")
        else:
            out[key] = _compact(value)
    return out


BUS_TOOLS = ("create_bus", "set_track_send", "update_bus", "set_track_output", "remove_bus")


def compact_tool(spec: ToolSpec[Any, Any], *, buses: bool = False) -> Json:
    """An Ollama tool definition without the fields the toolbox fills in.

    ``buses`` keeps the bus target of effect tools, which few messages need.
    """
    schema = spec.input_schema()
    fields = spec.input_model.model_fields
    hidden = set(HIDDEN_FIELDS)
    if "session_id" in fields and fields["session_id"].is_required():
        hidden.add("session_id")
    if not buses and spec.name not in BUS_TOOLS:
        hidden.add("bus_id")
    properties = {
        name: _compact(prop)
        for name, prop in schema.get("properties", {}).items()
        if name not in hidden
    }
    required = [name for name in schema.get("required", []) if name not in hidden]
    parameters: Json = {"type": "object", "properties": properties}
    if required:
        parameters["required"] = required
    return {
        "type": "function",
        "function": {
            "name": spec.name,
            "description": spec.description.split(". ")[0].rstrip(".") + ".",
            "parameters": parameters,
        },
    }
