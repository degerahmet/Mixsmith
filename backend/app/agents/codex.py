"""OpenAI Codex CLI as an assistant provider.

Mixsmith runs the user's own ``codex`` executable with ``codex exec --json`` and reads
its JSONL event stream. It uses the login Codex already has (ChatGPT or API key, see
``codex login status``); Mixsmith never reads or asks for OpenAI credentials.

Inference is in OpenAI's cloud: prompts, the model's replies, and tool results (track
names, settings, measurements) leave this machine. Raw audio does not:

- The only tools Codex gets are Mixsmith's MCP server, scoped with ``--project`` to the
  one project in the conversation. No studio tool returns audio data.
- Codex runs in a scratch folder under ``DATA_DIR/assistant/codex/`` that holds only a copy
  of our skills, never in a project workspace, with the read-only sandbox and approval
  policy ``never`` (sandbox denials are not escalated). Its shell, web search, browser,
  computer use, image, and plugin tools are switched off, so it cannot read files itself.
- ``--ignore-user-config`` keeps the user's own MCP servers and plugins out of the run.

Mixsmith detects what the installed CLI supports (``--help`` output and ``codex features
list``) instead of trusting the version number; docs/assistants.md lists the versions
this was tested with.
"""

import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.agents.base import (
    AgentError,
    AgentErrorCode,
    AgentEvent,
    AgentProvider,
    AgentTurn,
    AssistantMessage,
    Availability,
    CancelToken,
    Done,
    ErrorEvent,
    ModelCapabilities,
    ModelInfo,
    ModelList,
    Notice,
    ProviderInfo,
    SessionStarted,
    StructuredRequest,
    StructuredResponse,
    TextDelta,
    ToolCallFinished,
    ToolCallStarted,
    Usage,
)
from app.agents.config import AssistantConfig
from app.agents.prompts import system_prompt
from app.agents.skills import get_skills
from app.agents.toolbox import Toolbox
from app.core.config import settings

logger = logging.getLogger(__name__)

# Versions this integration was run against. Others work if they pass the capability
# check below; the Settings page shows a warning for them.
TESTED_VERSIONS = ("0.162.1",)
TESTED_VERSION_TUPLES = frozenset(
    (int(a), int(b), int(c)) for a, b, c in (v.split(".") for v in TESTED_VERSIONS)
)
MIN_VERSION = (0, 162, 0)

# Flags Mixsmith cannot work without.
REQUIRED_EXEC_FLAGS = frozenset({"--json", "--sandbox", "--config", "--skip-git-repo-check"})
REQUIRED_RESUME_FLAGS = frozenset({"--json", "--config"})

# Codex features switched off for every run, when this CLI knows them.
DISABLED_FEATURES = (
    "shell_tool",
    "unified_exec",
    "apps",
    "plugins",
    "browser_use",
    "browser_use_external",
    "computer_use",
    "image_generation",
    "view_image",
    "in_app_browser",
    "multi_agent",
    "memories",
    "hooks",
)

MCP_SERVER_NAME = "mixsmith"
BACKEND_DIR = Path(__file__).resolve().parents[2]

SEARCH_DIRS = (
    "~/.local/bin",
    "/opt/homebrew/bin",
    "/usr/local/bin",
    "~/.npm-global/bin",
    "~/.bun/bin",
    "~/.cargo/bin",
)

# Codex thread ids are UUIDs. Anything else is refused so it can never become a flag.
THREAD_ID = re.compile(r"^[0-9a-fA-F][0-9a-fA-F-]{7,63}$")
FLAG = re.compile(r"(?<![\w-])(--[a-z][a-z0-9-]*)")
VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)")

PROBE_TIMEOUT = 20.0
KILL_GRACE_SECONDS = 5.0
STDERR_TAIL = 8192


INFO = ProviderInfo(
    id="codex",
    name="OpenAI Codex CLI",
    inference="cloud",
    summary="Runs your installed Codex CLI with the login it already has. The model runs in "
    "OpenAI's cloud.",
    data_notice="Your messages, the assistant's replies, and tool results (track names, mixer "
    "and effect settings, loudness and spectrum measurements) are sent to OpenAI. Audio files "
    "are never sent: Codex can only use Mixsmith's tools, which return measurements, not audio.",
)


@dataclass(frozen=True)
class CodexProbe:
    path: str
    version: str | None
    exec_flags: frozenset[str]
    resume_flags: frozenset[str]
    has_resume: bool
    features: frozenset[str]
    has_debug_models: bool

    @property
    def version_tuple(self) -> tuple[int, int, int] | None:
        match = VERSION.search(self.version or "")
        if not match:
            return None
        return (int(match[1]), int(match[2]), int(match[3]))

    def missing_flags(self) -> list[str]:
        missing = sorted(REQUIRED_EXEC_FLAGS - self.exec_flags)
        if self.has_resume:
            missing += sorted(f"resume {f}" for f in REQUIRED_RESUME_FLAGS - self.resume_flags)
        return missing

    def capabilities(self) -> dict[str, bool]:
        version = self.version_tuple
        return {
            "json_events": "--json" in self.exec_flags,
            "read_only_sandbox": "--sandbox" in self.exec_flags,
            "resume": self.has_resume and not (REQUIRED_RESUME_FLAGS - self.resume_flags),
            "isolated_config": "--ignore-user-config" in self.exec_flags,
            "disable_features": "--disable" in self.exec_flags,
            "shell_disabled": "shell_tool" in self.features,
            "model_discovery": self.has_debug_models,
            "mcp_tools": "--config" in self.exec_flags,
            "streaming": "--json" in self.exec_flags,
            "cancellation": True,
            "tested_version": version is not None and version in TESTED_VERSION_TUPLES,
            "minimum_version": version is not None and version >= MIN_VERSION,
        }


def parse_flags(help_text: str) -> frozenset[str]:
    return frozenset(FLAG.findall(help_text))


def parse_commands(help_text: str) -> frozenset[str]:
    """Subcommand names from a clap ``Commands:`` section."""
    names: set[str] = set()
    in_commands = False
    for line in help_text.splitlines():
        if line.strip() == "Commands:":
            in_commands = True
            continue
        if in_commands:
            if not line.strip() or not line.startswith("  "):
                if line.strip() and not line.startswith(" "):
                    in_commands = False
                continue
            match = re.match(r"^\s{2}([a-z][\w-]*)\s", line)
            if match:
                names.add(match[1])
    return frozenset(names)


def parse_features(text: str) -> frozenset[str]:
    """Feature names from ``codex features list``, leaving out removed ones."""
    names = set()
    for line in text.splitlines():
        parts = line.split()
        if (
            len(parts) >= 2
            and re.fullmatch(r"[a-z][a-z0-9_]*", parts[0])
            and "removed" not in parts
        ):
            names.add(parts[0])
    return frozenset(names)


def find_executable(config: AssistantConfig) -> str | None:
    configured = config.codex.executable
    if configured:
        return configured if _usable(Path(configured)) else None
    found = shutil.which("codex")
    if found:
        return found
    for folder in SEARCH_DIRS:
        candidate = Path(folder).expanduser() / "codex"
        if _usable(candidate):
            return str(candidate)
    return None


def _usable(path: Path) -> bool:
    # Only run a file named like the Codex CLI, so the setting cannot point at a shell.
    return path.name.lower().startswith("codex") and path.is_file() and os.access(path, os.X_OK)


def _run(args: list[str], timeout: float = PROBE_TIMEOUT) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env=_environment(),
        check=False,
    )


def _environment() -> dict[str, str]:
    env = dict(os.environ)
    env["NO_COLOR"] = "1"
    env.setdefault("TERM", "dumb")
    return env


_probe_cache: dict[tuple[str, int, int], CodexProbe] = {}
_probe_lock = threading.Lock()


def probe(path: str) -> CodexProbe:
    """Inspect the CLI at ``path``. Cached per file (path, size, mtime)."""
    stat = Path(path).stat()
    key = (path, stat.st_size, stat.st_mtime_ns)
    with _probe_lock:
        cached = _probe_cache.get(key)
    if cached:
        return cached

    version_out = _run([path, "--version"])
    version = (version_out.stdout or version_out.stderr).strip().splitlines()
    exec_help = _run([path, "exec", "--help"]).stdout
    has_resume = "resume" in parse_commands(exec_help)
    resume_help = _run([path, "exec", "resume", "--help"]).stdout if has_resume else ""
    features_out = _run([path, "features", "list"])
    debug_help = _run([path, "debug", "--help"])
    result = CodexProbe(
        path=path,
        version=version[0] if version else None,
        exec_flags=parse_flags(exec_help),
        resume_flags=parse_flags(resume_help),
        has_resume=has_resume,
        features=parse_features(features_out.stdout)
        if features_out.returncode == 0
        else frozenset(),
        has_debug_models=debug_help.returncode == 0
        and "models" in parse_commands(debug_help.stdout),
    )
    with _probe_lock:
        _probe_cache[key] = result
    return result


def login_status(path: str) -> tuple[bool, str | None]:
    """Whether Codex is logged in, and how. Reads only the CLI's own status output."""
    out = _run([path, "login", "status"])
    text = f"{out.stdout}\n{out.stderr}".lower()
    if out.returncode != 0 or "not logged in" in text:
        return False, None
    if "chatgpt" in text:
        return True, "chatgpt"
    if "api key" in text:
        return True, "api_key"
    return True, None


# Commands


def toml_value(value: Any) -> str:
    """A TOML literal for ``-c key=value``. JSON strings are valid TOML basic strings."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value)
    if isinstance(value, list | tuple):
        return "[" + ", ".join(toml_value(item) for item in value) + "]"
    if isinstance(value, dict):
        items = []
        for key, item in value.items():
            if not re.fullmatch(r"[A-Za-z0-9_-]+", key):
                raise ValueError(f"Unsafe TOML key {key!r}")
            items.append(f"{key} = {toml_value(item)}")
        return "{" + ", ".join(items) + "}"
    raise TypeError(f"Cannot write {type(value).__name__} as TOML")


def mcp_server_env() -> dict[str, str]:
    env = {"DATA_DIR": str(settings.data_dir)}
    # A SQLite URL holds no secret; other URLs are read from .env by the server itself
    # (it runs in backend/), so they never appear on a command line.
    if settings.database_url.startswith("sqlite"):
        env["DATABASE_URL"] = settings.database_url
    return env


def config_overrides(
    project_id: str, *, read_only_tools: bool = False, toolbox: "Toolbox | None" = None
) -> list[tuple[str, Any]]:
    prefix = f"mcp_servers.{MCP_SERVER_NAME}"
    server_args = ["-m", "app.mcp", "--project", project_id]
    if read_only_tools:
        # Agent planning: Codex may look, never change. Changes run in Mixsmith's executor.
        server_args.append("--read-only")
    if toolbox is not None:
        # The same guard rails as local tool calls, enforced inside the MCP server.
        server_args += ["--tools", ",".join(sorted(toolbox.names()))]
        if toolbox.max_calls is not None:
            server_args += ["--max-calls", str(max(0, toolbox.max_calls - toolbox.calls))]
        if toolbox.session_id is not None:
            server_args += ["--session", str(toolbox.session_id)]
    return [
        ("sandbox_mode", "read-only"),
        ("approval_policy", "never"),
        ("web_search", "disabled"),
        (f"{prefix}.command", sys.executable),
        (f"{prefix}.args", server_args),
        (f"{prefix}.cwd", str(BACKEND_DIR)),
        (f"{prefix}.env", mcp_server_env()),
        (f"{prefix}.startup_timeout_sec", 30),
        # Renders and exports can wait up to 600 s inside a tool call.
        (f"{prefix}.tool_timeout_sec", 660),
    ]


def build_command(
    probe_result: CodexProbe,
    turn: AgentTurn,
    *,
    read_only_tools: bool = False,
    output_schema: Path | None = None,
) -> list[str]:
    """The argument list for one turn. The prompt goes on stdin (``-``).

    ``read_only_tools`` starts the Mixsmith MCP server with only its read-only tools;
    ``output_schema`` asks Codex for a final answer matching that JSON schema file.
    """
    resume_id = turn.provider_session_id
    resume = bool(resume_id) and probe_result.has_resume
    if resume and not THREAD_ID.fullmatch(resume_id or ""):
        raise AgentError("invalid_request", "The saved Codex session id is not valid")
    flags = probe_result.resume_flags if resume else probe_result.exec_flags

    args = [probe_result.path, "exec"]
    if resume:
        args.append("resume")
    args += ["--json", "--skip-git-repo-check"]
    if "--ignore-user-config" in flags:
        args.append("--ignore-user-config")
    if not resume:
        args += ["--sandbox", "read-only"]
    for key, value in config_overrides(
        turn.project_id, read_only_tools=read_only_tools, toolbox=turn.toolbox
    ):
        args += ["-c", f"{key}={toml_value(value)}"]
    if output_schema is not None and "--output-schema" in flags:
        args += ["--output-schema", str(output_schema)]
    for feature in DISABLED_FEATURES:
        if feature not in probe_result.features:
            continue
        if "--disable" in flags:
            args += ["--disable", feature]
        else:
            args += ["-c", f"features.{feature}=false"]
    model = turn.model or turn.config.codex.model
    if model:
        args += ["--model", model]
    if resume and resume_id:
        args.append(resume_id)
    args.append("-")
    if any("dangerously" in arg or arg == "danger-full-access" for arg in args):
        raise AssertionError("Refusing to run Codex without its sandbox")
    return args


def compose_prompt(turn: AgentTurn, resuming: bool) -> str:
    context = [turn.context] if turn.context else []
    if resuming:
        # The thread has the core instructions; skills and project state are new each time.
        return "\n\n".join([*context, f"User request:\n{turn.prompt}"]) if context else turn.prompt
    parts = [turn.instructions or system_prompt(turn.project_id, tools=True), *context]
    if turn.history:
        # The CLI cannot resume this conversation, so replay it as text.
        transcript = "\n".join(f"{m.role.upper()}: {m.content}" for m in turn.history)
        parts.append(f"Conversation so far:\n{transcript}")
    parts.append(f"User request:\n{turn.prompt}")
    return "\n\n".join(parts)


# Events


def classify_error(message: str) -> tuple[AgentErrorCode, str, bool]:
    """Map a Codex error message to (code, readable message, retryable)."""
    text = message
    try:
        payload = json.loads(message)
        inner = payload.get("error", payload) if isinstance(payload, dict) else {}
        if isinstance(inner, dict) and isinstance(inner.get("message"), str):
            text = inner["message"]
    except (ValueError, AttributeError):
        pass
    lower = message.lower()
    if "usage limit" in lower or "rate limit" in lower or '"status":429' in lower:
        return "rate_limited", text, True
    if "model_not_found" in lower or "model is not supported" in lower:
        return "model_not_found", text, False
    if "not logged in" in lower or "unauthorized" in lower or '"status":401' in lower:
        return "not_authenticated", text, False
    return "provider_error", text, False


def _text_of(result: Any, limit: int = 240) -> str:
    """A short readable summary of an MCP tool result."""
    if isinstance(result, dict):
        content = result.get("content")
        if isinstance(content, list):
            texts = [c.get("text", "") for c in content if isinstance(c, dict)]
            joined = " ".join(t for t in texts if t)
            if joined:
                return joined[:limit]
        structured = result.get("structured_content") or result.get("structuredContent")
        if structured is not None:
            return json.dumps(structured)[:limit]
    if isinstance(result, str):
        return result[:limit]
    return "done"


class CodexEventMapper:
    """Turns ``codex exec --json`` lines into ``AgentEvent``s. Pure, for testing."""

    def __init__(self, model: str | None) -> None:
        self.model = model
        self.thread_id: str | None = None
        self.failed = False
        self.completed = False
        self.usage: Usage | None = None
        self.messages: list[str] = []
        self._partial: dict[str, str] = {}

    def feed(self, event: dict[str, Any]) -> list[AgentEvent]:
        kind = event.get("type")
        if kind == "thread.started":
            self.thread_id = str(event.get("thread_id") or "") or None
            return [
                SessionStarted(
                    provider="codex", model=self.model, provider_session_id=self.thread_id
                )
            ]
        if kind == "turn.completed":
            self.completed = True
            usage = event.get("usage") or {}
            self.usage = Usage(
                input_tokens=usage.get("input_tokens"), output_tokens=usage.get("output_tokens")
            )
            return []
        if kind == "turn.failed":
            error = event.get("error") or {}
            return self._error(str(error.get("message") or "Codex could not finish the turn"))
        if kind == "error":
            return self._error(str(event.get("message") or "Codex reported an error"))
        if kind in ("item.started", "item.updated", "item.completed"):
            item = event.get("item")
            if isinstance(item, dict):
                return self._item(kind.removeprefix("item."), item)
        return []

    def _error(self, message: str) -> list[AgentEvent]:
        if self.failed:
            return []  # turn.failed repeats the error event before it
        self.failed = True
        code, text, retryable = classify_error(message)
        return [ErrorEvent(code=code, message=text, retryable=retryable)]

    def _item(self, phase: str, item: dict[str, Any]) -> list[AgentEvent]:
        item_type = item.get("type")
        item_id = str(item.get("id") or "")
        if item_type == "agent_message":
            text = str(item.get("text") or "")
            seen = self._partial.get(item_id, "")
            events: list[AgentEvent] = []
            if text.startswith(seen) and len(text) > len(seen):
                events.append(TextDelta(text=text[len(seen) :]))
            elif not text.startswith(seen):
                events.append(TextDelta(text=text))
            self._partial[item_id] = text
            if phase == "completed":
                self.messages.append(text)
                events.append(AssistantMessage(text=text))
            return events
        if item_type == "mcp_tool_call":
            name = str(item.get("tool") or "tool")
            server = item.get("server")
            if server and server != MCP_SERVER_NAME:
                name = f"{server}.{name}"
            if phase == "started":
                arguments = item.get("arguments")
                if isinstance(arguments, str):
                    try:
                        arguments = json.loads(arguments)
                    except ValueError:
                        arguments = {"raw": arguments}
                return [
                    ToolCallStarted(
                        call_id=item_id,
                        name=name,
                        arguments=arguments if isinstance(arguments, dict) else {},
                    )
                ]
            if phase == "completed":
                error = item.get("error")
                failed = bool(error) or item.get("status") == "failed"
                if isinstance(error, dict):
                    error = error.get("message")
                return [
                    ToolCallFinished(
                        call_id=item_id,
                        name=name,
                        ok=not failed,
                        summary=str(error)[:240]
                        if failed and error
                        else _text_of(item.get("result")),
                        error_code="tool_error" if failed else None,
                    )
                ]
            return []
        if item_type == "command_execution":
            # Shell is disabled; report it anyway if a CLI version runs one.
            command = str(item.get("command") or "")
            if phase == "started":
                return [
                    ToolCallStarted(call_id=item_id, name="shell", arguments={"command": command})
                ]
            if phase == "completed":
                ok = item.get("exit_code") == 0
                return [
                    ToolCallFinished(
                        call_id=item_id,
                        name="shell",
                        ok=ok,
                        summary=str(item.get("aggregated_output") or "")[:240],
                        error_code=None if ok else "command_failed",
                    )
                ]
            return []
        if item_type == "error" and phase == "completed":
            return [Notice(level="warning", message=str(item.get("message") or ""))]
        return []


# Provider


class CodexProvider(AgentProvider):
    info = INFO

    def check_availability(self, config: AssistantConfig) -> Availability:
        now = datetime.now(UTC)
        path = find_executable(config)
        if path is None:
            hint = (
                f"No usable codex executable at {config.codex.executable}"
                if config.codex.executable
                else "Codex CLI was not found on PATH. Install it (npm install -g @openai/codex) "
                "or set its path in Settings."
            )
            return Availability(
                available=False,
                installed=False,
                error_code="not_installed",
                message=hint,
                checked_at=now,
            )
        try:
            result = probe(path)
            authenticated, method = login_status(path)
        except (OSError, subprocess.SubprocessError) as exc:
            return Availability(
                available=False,
                installed=True,
                location=path,
                error_code="unavailable",
                message=f"Could not run Codex: {exc}",
                checked_at=now,
            )
        caps = result.capabilities()
        missing = result.missing_flags()
        base = {
            "installed": True,
            "version": result.version,
            "location": path,
            "authenticated": authenticated,
            "auth_method": method,
            "capabilities": caps,
            "checked_at": now,
        }
        if missing or not caps["minimum_version"]:
            detail = f" (missing: {', '.join(missing)})" if missing else ""
            return Availability(
                available=False,
                error_code="unsupported_version",
                message=f"This Codex CLI is too old for Mixsmith{detail}. Run `codex update`.",
                **base,
            )
        if not authenticated:
            return Availability(
                available=False,
                error_code="not_authenticated",
                message="Codex is not logged in. Run `codex login` in a terminal.",
                **base,
            )
        if not config.codex.cloud_consent:
            return Availability(
                available=False,
                error_code="consent_required",
                message="Codex is ready. Allow cloud inference in Settings to use it.",
                **base,
            )
        message = None
        if not caps["tested_version"]:
            message = (
                f"Codex {result.version} has not been tested with Mixsmith (tested: "
                f"{', '.join(TESTED_VERSIONS)}). It passed the capability check."
            )
        return Availability(available=True, message=message, **base)

    def _require(self, config: AssistantConfig) -> CodexProbe:
        availability = self.check_availability(config)
        if not availability.available or availability.location is None:
            raise AgentError(
                availability.error_code or "unavailable",
                availability.message or "Codex is not available",
            )
        return probe(availability.location)

    def list_models(self, config: AssistantConfig) -> ModelList:
        path = find_executable(config)
        if path is None:
            raise AgentError("not_installed", "Codex CLI was not found")
        result = probe(path)
        if not result.has_debug_models:
            return ModelList(
                provider="codex",
                supported=False,
                models=[],
                message="This Codex CLI cannot list models; Codex picks its default.",
            )
        out = _run([path, "debug", "models"], timeout=30)
        try:
            catalog = json.loads(out.stdout)
            raw = catalog.get("models", []) if isinstance(catalog, dict) else catalog
        except ValueError as exc:
            raise AgentError("provider_error", "Codex returned an unreadable model list") from exc
        models = [
            ModelInfo(
                name=str(m["slug"]),
                display_name=m.get("display_name"),
                context_length=m.get("context_window"),
                supports_tools=True,
            )
            for m in raw
            if isinstance(m, dict) and m.get("slug") and m.get("visibility", "list") == "list"
        ]
        return ModelList(provider="codex", supported=True, models=models)

    def model_capabilities(self, config: AssistantConfig, model: str | None) -> ModelCapabilities:
        probe_result = self._require(config)
        schema = "--output-schema" in probe_result.exec_flags
        return ModelCapabilities(
            provider="codex",
            model=model or config.codex.model,
            installed=True,
            structured_output=True,
            tools=True,
            notes=[]
            if schema
            else ["This Codex CLI has no --output-schema; plans are parsed from its reply."],
        )

    def generate_structured(
        self, request: StructuredRequest, cancel: CancelToken
    ) -> StructuredResponse:
        """Plan with Codex: one ``codex exec`` run, never resumed, with only read-only
        Mixsmith tools and the plan schema as ``--output-schema``. Its last message is the
        JSON plan."""
        probe_result = self._require(request.config)
        timeout = int(min(3600, max(30, request.timeout_seconds)))
        config = request.config.model_copy(
            update={
                "codex": request.config.codex.model_copy(update={"turn_timeout_seconds": timeout})
            }
        )
        turn = AgentTurn(
            project_id=request.project_id,
            prompt=request.prompt,
            config=config,
            model=request.model,
        )
        scratch = re.sub(r"[^A-Za-z0-9_-]", "", request.scratch_id or uuid.uuid4().hex)[:64]
        workdir = settings.data_dir / "assistant" / "codex" / f"plan-{scratch or 'scratch'}"
        workdir.mkdir(parents=True, exist_ok=True)
        started = time.monotonic()
        try:
            schema_file = workdir / "plan-schema.json"
            schema_file.write_text(json.dumps(request.schema), encoding="utf-8")
            command = build_command(
                probe_result, turn, read_only_tools=request.read_tools, output_schema=schema_file
            )
            prompt = f"{request.system}\n\n{request.prompt}"
            messages: list[str] = []
            error: ErrorEvent | None = None
            usage: Usage | None = None
            status = "failed"
            for event in self._stream(command, prompt, workdir, request.model, turn, cancel):
                if isinstance(event, AssistantMessage):
                    messages.append(event.text)
                elif isinstance(event, ErrorEvent) and error is None:
                    error = event
                elif isinstance(event, Done):
                    usage, status = event.usage, event.status
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
        if status == "cancelled" and (error is None or error.code != "timeout"):
            raise AgentError("cancelled", "The plan request was cancelled")
        if error is not None:
            raise AgentError(error.code, error.message, retryable=error.retryable)
        if status != "completed" or not messages:
            raise AgentError("provider_error", "Codex finished without a plan")
        return StructuredResponse(
            text=messages[-1],
            model=request.model or request.config.codex.model,
            input_tokens=usage.input_tokens if usage else None,
            output_tokens=usage.output_tokens if usage else None,
            duration_seconds=time.monotonic() - started,
        )

    def run_turn(self, turn: AgentTurn, cancel: CancelToken) -> Iterator[AgentEvent]:
        probe_result = self._require(turn.config)
        resuming = bool(turn.provider_session_id) and probe_result.capabilities()["resume"]
        if not resuming:
            turn.provider_session_id = None
        command = build_command(probe_result, turn)
        workdir = settings.data_dir / "assistant" / "codex" / (turn.conversation_id or "scratch")
        workdir.mkdir(parents=True, exist_ok=True)
        # Codex discovers skills in .agents/skills of its working folder. Its shell is off,
        # so it cannot open the files; the relevant ones are in the prompt as well.
        get_skills().install_for_codex(workdir)
        model = turn.model or turn.config.codex.model
        yield from self._stream(
            command, compose_prompt(turn, resuming), workdir, model, turn, cancel
        )

    def _stream(
        self,
        command: list[str],
        prompt: str,
        workdir: Path,
        model: str | None,
        turn: AgentTurn,
        cancel: CancelToken,
    ) -> Iterator[AgentEvent]:
        process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=workdir,
            env=_environment(),
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            # Own process group, so cancelling also stops the MCP server Codex started.
            start_new_session=True,
        )
        stderr_tail: list[str] = []
        drain = threading.Thread(target=_drain, args=(process, stderr_tail), daemon=True)
        drain.start()
        unregister = cancel.on_cancel(lambda: _terminate(process))
        timer = threading.Timer(
            turn.config.codex.turn_timeout_seconds, lambda: cancel.cancel("timeout")
        )
        timer.daemon = True
        timer.start()
        mapper = CodexEventMapper(model)
        try:
            try:
                assert process.stdin is not None
                process.stdin.write(prompt)
                process.stdin.close()
            except (BrokenPipeError, OSError):
                pass
            assert process.stdout is not None
            for line in process.stdout:
                line = line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if isinstance(event, dict):
                    yield from mapper.feed(event)
            process.wait()
        finally:
            timer.cancel()
            unregister()
            if process.poll() is None:
                _terminate(process)
            drain.join(timeout=2)

        if cancel.cancelled:
            if cancel.reason == "timeout":
                yield ErrorEvent(
                    code="timeout",
                    message="Codex did not finish within "
                    f"{turn.config.codex.turn_timeout_seconds} s",
                    retryable=True,
                )
            yield Done(status="cancelled", usage=mapper.usage)
            return
        if mapper.failed:
            yield Done(status="failed", usage=mapper.usage)
            return
        if process.returncode != 0 and not mapper.completed:
            tail = "".join(stderr_tail)[-500:].strip()
            code, text, retryable = classify_error(tail or "Codex exited unexpectedly")
            yield ErrorEvent(
                code=code,
                message=text or f"Codex exited with {process.returncode}",
                retryable=retryable,
            )
            yield Done(status="failed", usage=mapper.usage)
            return
        # A resumed thread starts from its saved total, so Codex reports the whole thread.
        yield Done(status="completed", usage=mapper.usage, usage_is_session_total=True)


def _drain(process: subprocess.Popen[str], tail: list[str]) -> None:
    assert process.stderr is not None
    size = 0
    for chunk in process.stderr:
        tail.append(chunk)
        size += len(chunk)
        while size > STDERR_TAIL and len(tail) > 1:
            size -= len(tail.pop(0))


def _terminate(process: subprocess.Popen[str]) -> None:
    if process.poll() is not None:
        return
    try:
        if hasattr(os, "killpg"):
            os.killpg(process.pid, signal.SIGTERM)
        else:
            process.terminate()
        process.wait(timeout=KILL_GRACE_SECONDS)
    except subprocess.TimeoutExpired:
        if hasattr(os, "killpg"):
            os.killpg(process.pid, signal.SIGKILL)
        else:
            process.kill()
    except (ProcessLookupError, PermissionError):
        pass
