"""Ollama as an assistant provider: a Llama (or other) model running on this machine.

Mixsmith talks to the local Ollama service over HTTP (``/api/version``, ``/api/tags``,
``/api/show``, ``/api/chat``) and runs the tool loop itself, calling the same tool
registry the MCP server exposes (``app.tools.studio.REGISTRY``), scoped to one project.

Nothing leaves the machine: ``OllamaConfig.base_url`` only accepts loopback hosts.

Models differ a lot in how well they call tools, so the loop is defensive:

- Bounded: at most ``max_tool_rounds`` model calls with tools and ``max_tool_calls``
  tool calls per turn, then one last call without tools for a final answer.
- Every call is checked before it runs: the tool must exist, the arguments must be a
  JSON object of reasonable size, and the registry validates them against the tool's
  Pydantic model. Errors go back to the model so it can correct itself; repeated
  identical calls and runs of invalid calls end the loop.
- A model that writes a tool call as JSON text instead of using the tool-call field gets
  it parsed and validated the same way.
- A model without tool support (``/api/show`` capabilities, or a 400 from /api/chat)
  gets a read-only snapshot of the session instead, and is told it cannot change it.
"""

import contextlib
import http.client
import json
import logging
import re
import socket
import threading
import time
import uuid
from collections.abc import Callable, Generator, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy.orm import Session

from app.agents.base import (
    AgentError,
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
from app.agents.config import AssistantConfig, OllamaConfig
from app.agents.prompts import system_prompt

logger = logging.getLogger(__name__)

# Streaming responses that carry tool calls arrived in Ollama 0.8.0. Older servers get
# non-streamed tool rounds.
STREAM_TOOLS_VERSION = (0, 8, 0)
# JSON-schema structured outputs ("format": {...}) arrived in Ollama 0.5.0; older servers
# get "format": "json" and the plan is validated after parsing.
STRUCTURED_VERSION = (0, 5, 0)
# Tool calling itself arrived in 0.3.0.
TOOLS_VERSION = (0, 3, 0)

MAX_ARGUMENT_CHARS = 20_000
MAX_INVALID_CALLS_IN_A_ROW = 3
MAX_IDENTICAL_CALLS = 2
CHARS_PER_TOKEN = 3.5
PROBE_TIMEOUT = 5.0

INFO = ProviderInfo(
    id="ollama",
    name="Ollama",
    inference="local",
    summary="Runs a model you pulled with Ollama, such as Llama 3.1, on this machine.",
    data_notice="Everything stays on this machine. Mixsmith only connects to Ollama on "
    "localhost, and the model sees measurements and settings, never raw audio.",
)


class ToolsUnsupportedError(Exception):
    """The server said this model cannot take tools."""


class OllamaClient:
    """A small client for the Ollama HTTP API (standard library only)."""

    def __init__(self, base_url: str, timeout: float) -> None:
        parts = urlsplit(base_url)
        self.base_url = base_url
        self.https = parts.scheme == "https"
        self.host = parts.hostname or "127.0.0.1"
        self.port = parts.port or (443 if self.https else 80)
        self.timeout = timeout

    def _connection(self, timeout: float | None = None) -> http.client.HTTPConnection:
        cls = http.client.HTTPSConnection if self.https else http.client.HTTPConnection
        return cls(self.host, self.port, timeout=timeout or self.timeout)

    def request(
        self, method: str, path: str, body: Any = None, timeout: float | None = None
    ) -> Any:
        conn = self._connection(timeout)
        try:
            response = self._send(conn, method, path, body)
            data = response.read()
            if response.status >= 400:
                raise self._http_error(response.status, data, path, body)
            return json.loads(data or b"null")
        except (TimeoutError, ConnectionError, OSError) as exc:
            raise self._unreachable(exc) from exc
        finally:
            conn.close()

    def stream(self, path: str, body: Any, cancel: CancelToken) -> Iterator[dict[str, Any]]:
        """POST and yield NDJSON objects. Cancelling shuts the socket down at once."""
        conn = self._connection()
        unregister: Callable[[], None] = lambda: None  # noqa: E731
        try:
            try:
                response = self._send(conn, "POST", path, body)
            except (TimeoutError, ConnectionError, OSError) as exc:
                if cancel.cancelled:
                    return
                raise self._unreachable(exc) from exc
            if response.status >= 400:
                raise self._http_error(response.status, response.read(), path, body)
            unregister = cancel.on_cancel(lambda: _shutdown(conn))
            while not cancel.cancelled:
                try:
                    line = response.readline()
                except (OSError, ValueError, http.client.HTTPException) as exc:
                    if cancel.cancelled:
                        return
                    raise self._unreachable(exc) from exc
                if not line:
                    return
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                if isinstance(item, dict):
                    if item.get("error"):
                        raise AgentError("provider_error", f"Ollama: {item['error']}")
                    yield item
        finally:
            unregister()
            conn.close()

    def _send(
        self, conn: http.client.HTTPConnection, method: str, path: str, body: Any
    ) -> http.client.HTTPResponse:
        payload = None if body is None else json.dumps(body).encode()
        headers = {"Content-Type": "application/json"} if payload is not None else {}
        conn.request(method, path, body=payload, headers=headers)
        return conn.getresponse()

    def _unreachable(self, exc: BaseException) -> AgentError:
        if isinstance(exc, socket.timeout | TimeoutError):
            return AgentError(
                "timeout", f"Ollama at {self.base_url} did not answer in time", retryable=True
            )
        return AgentError(
            "unavailable",
            f"Ollama is not running at {self.base_url}. Start it with `ollama serve` "
            "or open the Ollama app.",
            retryable=True,
        )

    def _http_error(self, status: int, data: bytes, path: str, body: Any) -> Exception:
        try:
            message = str(json.loads(data).get("error") or "")
        except (ValueError, AttributeError):
            message = data.decode(errors="replace")[:300]
        lower = message.lower()
        model = body.get("model") if isinstance(body, dict) else None
        if "does not support tools" in lower:
            return ToolsUnsupportedError(message)
        if status == 404 and ("not found" in lower or path in ("/api/show", "/api/chat")):
            return AgentError(
                "model_not_found",
                f"The model {model!r} is not installed. Run `ollama pull {model}`."
                if model
                else f"Ollama: {message or 'not found'}",
            )
        if "context" in lower and ("length" in lower or "exceed" in lower):
            return AgentError("context_overflow", f"Ollama: {message}")
        return AgentError("provider_error", f"Ollama ({status}): {message or 'request failed'}")


def _shutdown(conn: http.client.HTTPConnection) -> None:
    sock = conn.sock
    if sock is not None:
        with contextlib.suppress(OSError):
            sock.shutdown(socket.SHUT_RDWR)


def parse_version(text: str | None) -> tuple[int, int, int] | None:
    match = re.search(r"(\d+)\.(\d+)\.(\d+)", text or "")
    return (int(match[1]), int(match[2]), int(match[3])) if match else None


def context_length(show: dict[str, Any]) -> int | None:
    info = show.get("model_info")
    if isinstance(info, dict):
        for key, value in info.items():
            if key.endswith(".context_length") and isinstance(value, int):
                return value
    return None


def is_llama(name: str, details: dict[str, Any] | None) -> bool:
    details = details or {}
    families = [details.get("family"), *(details.get("families") or [])]
    return name.lower().startswith("llama") or any(
        isinstance(f, str) and f.lower().startswith("llama") for f in families
    )


# Tool calls


@dataclass
class ToolCall:
    name: str
    arguments: Any
    call_id: str = field(default_factory=lambda: f"call_{uuid.uuid4().hex[:12]}")


def normalize_tool_calls(raw: Any) -> list[ToolCall]:
    """Tool calls from an Ollama message, as name and raw arguments (not yet checked)."""
    calls: list[ToolCall] = []
    if not isinstance(raw, list):
        return calls
    for item in raw:
        if not isinstance(item, dict):
            continue
        function = item.get("function", item)
        if not isinstance(function, dict):
            continue
        name = function.get("name")
        call = ToolCall(name=str(name or ""), arguments=function.get("arguments", {}))
        if isinstance(item.get("id"), str) and item["id"]:
            call.call_id = item["id"]
        calls.append(call)
    return calls


FENCE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL)


def parse_text_tool_calls(content: str, tool_names: set[str]) -> list[ToolCall]:
    """Tool calls a model wrote as JSON text instead of using ``tool_calls``.

    Accepts ``{"name": ..., "arguments"|"parameters": {...}}``, the same wrapped in
    ``{"function": ...}``, or a list or ``{"tool_calls": [...]}`` of those. The whole
    message must be the JSON (optionally fenced), and every name must be a real tool.
    """
    text = content.strip()
    fenced = FENCE.match(text)
    if fenced:
        text = fenced[1].strip()
    if not text.startswith(("{", "[")):
        return []
    try:
        data = json.loads(text)
    except ValueError:
        return []
    if isinstance(data, dict) and isinstance(data.get("tool_calls"), list):
        data = data["tool_calls"]
    items = data if isinstance(data, list) else [data]
    calls: list[ToolCall] = []
    for item in items:
        if not isinstance(item, dict):
            return []
        function = item.get("function", item)
        if not isinstance(function, dict):
            return []
        name = function.get("name")
        if name not in tool_names:
            return []
        arguments = function.get("arguments", function.get("parameters", {}))
        calls.append(ToolCall(name=str(name), arguments=arguments))
    return calls


def check_arguments(call: ToolCall, tool_names: set[str]) -> dict[str, Any] | dict[str, Any]:
    """Return the arguments as a dict, or raise ``ValueError`` with a message for the model.
    The registry validates them against the tool's schema afterwards."""
    if call.name not in tool_names:
        raise ValueError(
            f"There is no tool named {call.name!r}. "
            f"Available tools: {', '.join(sorted(tool_names))}"
        )
    arguments = call.arguments
    if isinstance(arguments, str):
        if len(arguments) > MAX_ARGUMENT_CHARS:
            raise ValueError("The arguments are too long")
        try:
            arguments = json.loads(arguments) if arguments.strip() else {}
        except ValueError:
            raise ValueError("The arguments must be a JSON object") from None
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise ValueError("The arguments must be a JSON object")
    if len(json.dumps(arguments)) > MAX_ARGUMENT_CHARS:
        raise ValueError("The arguments are too long")
    return arguments


def summarize_result(result: dict[str, Any]) -> tuple[bool, str, str | None]:
    """(ok, short readable summary, error code) of a registry ``call`` result."""
    if not result.get("ok"):
        error = result.get("error") or {}
        return False, str(error.get("message") or "The tool failed")[:240], error.get("code")
    payload = result.get("result")
    if isinstance(payload, dict):
        keys = ", ".join(list(payload)[:6])
        if "revision" in payload:
            return True, f"done (revision {payload['revision']})", None
        return True, f"returned {keys}" if keys else "done", None
    return True, "done", None


# Context


def estimate_tokens(messages: list[dict[str, Any]]) -> int:
    chars = sum(
        len(str(m.get("content") or "")) + len(json.dumps(m.get("tool_calls") or []))
        for m in messages
    )
    return int(chars / CHARS_PER_TOKEN) + 4 * len(messages)


def fit_history(
    system: dict[str, Any], history: list[dict[str, Any]], user: dict[str, Any], budget: int
) -> list[dict[str, Any]]:
    """System prompt, as much recent history as fits, and the new message."""
    fixed = [system, user]
    if estimate_tokens(fixed) > budget:
        raise AgentError(
            "context_overflow",
            "This message does not fit the model's context. Shorten it or raise the context "
            "limit in Settings.",
        )
    kept: list[dict[str, Any]] = []
    for message in reversed(history):
        if estimate_tokens([*fixed, *kept, message]) > budget:
            break
        kept.insert(0, message)
    return [system, *kept, user]


def compact(messages: list[dict[str, Any]], budget: int) -> None:
    """Shorten the oldest tool results until the conversation fits ``budget``."""
    for message in messages:
        if estimate_tokens(messages) <= budget:
            return
        if message.get("role") == "tool" and len(str(message.get("content"))) > 200:
            message["content"] = str(message["content"])[:200] + " ...[shortened to fit context]"
    if estimate_tokens(messages) > budget:
        raise AgentError(
            "context_overflow",
            "The conversation no longer fits the model's context. Start a new conversation "
            "or raise the context limit in Settings.",
        )


# Provider


@dataclass
class ChatResult:
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0


class OllamaProvider(AgentProvider):
    info = INFO

    def __init__(
        self,
        registry: Any = None,
        session_factory: Callable[[], Session] | None = None,
    ) -> None:
        # Injected in tests; the real registry and database otherwise.
        self._registry = registry
        self._session_factory = session_factory
        self._show_cache: dict[tuple[str, str, str], dict[str, Any]] = {}
        self._lock = threading.Lock()

    @property
    def registry(self) -> Any:
        if self._registry is None:
            from app.tools.studio import REGISTRY

            self._registry = REGISTRY
        return self._registry

    def _context(self, project_id: str) -> Any:
        from app.tools import ProjectScope, ToolContext

        factory = self._session_factory
        if factory is None:
            from app.db.session import SessionLocal

            factory = SessionLocal
        return ToolContext(session_factory=factory, scope=ProjectScope.only(project_id))

    @staticmethod
    def client(config: OllamaConfig) -> OllamaClient:
        return OllamaClient(config.base_url, float(config.request_timeout_seconds))

    def check_availability(self, config: AssistantConfig) -> Availability:
        now = datetime.now(UTC)
        client = self.client(config.ollama)
        try:
            version = str(
                client.request("GET", "/api/version", timeout=PROBE_TIMEOUT).get("version") or ""
            )
        except AgentError as exc:
            return Availability(
                available=False,
                installed=False,
                location=config.ollama.base_url,
                error_code=exc.code,
                message=exc.message,
                checked_at=now,
            )
        parsed = parse_version(version)
        tools = parsed is None or parsed >= TOOLS_VERSION
        return Availability(
            available=True,
            installed=True,
            version=version or None,
            location=config.ollama.base_url,
            capabilities={
                "local_inference": True,
                "model_discovery": True,
                "streaming": True,
                "tool_calling": tools,
                "streamed_tool_calls": parsed is None or parsed >= STREAM_TOOLS_VERSION,
                "cancellation": True,
                "context_limit": True,
            },
            message=None if tools else "This Ollama is too old for tool calling; update it.",
            checked_at=now,
        )

    def _show(self, client: OllamaClient, name: str, digest: str = "") -> dict[str, Any]:
        key = (client.base_url, name, digest)
        with self._lock:
            cached = self._show_cache.get(key)
        if cached is not None and digest:
            return cached
        show = client.request("POST", "/api/show", {"model": name}, timeout=30)
        result = show if isinstance(show, dict) else {}
        with self._lock:
            self._show_cache[key] = result
        return result

    def list_models(self, config: AssistantConfig) -> ModelList:
        client = self.client(config.ollama)
        tags = client.request("GET", "/api/tags", timeout=10)
        models: list[ModelInfo] = []
        for entry in (tags or {}).get("models", []):
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or entry.get("model") or "")
            if not name:
                continue
            raw_details = entry.get("details")
            details: dict[str, Any] = raw_details if isinstance(raw_details, dict) else {}
            try:
                show = self._show(client, name, str(entry.get("digest") or ""))
            except AgentError:
                show = {}
            capabilities = show.get("capabilities")
            models.append(
                ModelInfo(
                    name=name,
                    family=details.get("family"),
                    parameter_size=details.get("parameter_size"),
                    size_bytes=entry.get("size"),
                    context_length=context_length(show),
                    supports_tools="tools" in capabilities
                    if isinstance(capabilities, list)
                    else None,
                    is_llama=is_llama(name, details),
                )
            )
        # Llama models first, then by name.
        models.sort(key=lambda m: (not m.is_llama, m.name))
        message = None if models else "No models installed. Run `ollama pull llama3.1:8b`."
        return ModelList(provider="ollama", supported=True, models=models, message=message)

    # Structured output (agent planning)

    def _version(self, client: OllamaClient) -> tuple[int, int, int] | None:
        return parse_version(
            str(client.request("GET", "/api/version", timeout=PROBE_TIMEOUT).get("version") or "")
        )

    def model_capabilities(self, config: AssistantConfig, model: str | None) -> ModelCapabilities:
        if not model:
            raise AgentError("invalid_request", "Choose an Ollama model first")
        client = self.client(config.ollama)
        version = self._version(client)
        try:
            show = self._show(client, model)
        except AgentError as exc:
            if exc.code != "model_not_found":
                raise
            return ModelCapabilities(
                provider="ollama",
                model=model,
                installed=False,
                structured_output=False,
                notes=[exc.message],
            )
        raw = show.get("capabilities")
        capabilities = raw if isinstance(raw, list) else None
        structured = version is None or version >= STRUCTURED_VERSION
        size = None
        try:
            for entry in (client.request("GET", "/api/tags", timeout=10) or {}).get("models", []):
                if isinstance(entry, dict) and model in (entry.get("name"), entry.get("model")):
                    size = entry.get("size")
        except AgentError:
            pass
        notes = []
        if not structured:
            notes.append("This Ollama is older than 0.5: plans use plain JSON mode.")
        if capabilities is not None and "completion" not in capabilities:
            notes.append("The model does not report text completion.")
        return ModelCapabilities(
            provider="ollama",
            model=model,
            installed=True,
            structured_output=structured,
            tools="tools" in capabilities if capabilities is not None else None,
            thinking="thinking" in capabilities if capabilities is not None else None,
            context_length=context_length(show),
            size_bytes=size if isinstance(size, int) else None,
            notes=notes,
        )

    def generate_structured(
        self, request: StructuredRequest, cancel: CancelToken
    ) -> StructuredResponse:
        config = request.config.ollama
        model = request.model or config.model
        caps = self.model_capabilities(request.config, model)
        if not caps.installed:
            raise AgentError(
                "model_not_found",
                f"The model {model!r} is not installed. Run `ollama pull {model}`.",
            )
        client = OllamaClient(config.base_url, request.timeout_seconds)
        # Temperature 0 and a fixed seed: the same context gives the same plan.
        options: dict[str, Any] = {"temperature": 0, "seed": 0}
        if request.num_ctx:
            options["num_ctx"] = (
                min(request.num_ctx, caps.context_length)
                if caps.context_length
                else request.num_ctx
            )
        if request.max_output_tokens:
            options["num_predict"] = request.max_output_tokens
        body: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": request.system},
                {"role": "user", "content": request.prompt},
            ],
            "stream": True,
            "options": options,
            "format": request.schema if caps.structured_output else "json",
        }
        if caps.thinking:
            # Plans need the answer only; hidden reasoning would cost tokens and memory.
            body["think"] = False
        if request.keep_alive is not None:
            body["keep_alive"] = request.keep_alive
        started = time.monotonic()
        text: list[str] = []
        input_tokens = output_tokens = None
        for chunk in client.stream("/api/chat", body, cancel):
            message = chunk.get("message") or {}
            text.append(str(message.get("content") or ""))
            if chunk.get("done"):
                input_tokens = int(chunk.get("prompt_eval_count") or 0)
                output_tokens = int(chunk.get("eval_count") or 0)
        if cancel.cancelled:
            raise AgentError("cancelled", "The plan request was cancelled")
        return StructuredResponse(
            text="".join(text),
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            duration_seconds=time.monotonic() - started,
        )

    def unload_model(self, config: AssistantConfig, model: str) -> bool:
        try:
            self.client(config.ollama).request(
                "POST", "/api/generate", {"model": model, "keep_alive": 0}, timeout=15
            )
        except AgentError:
            return False
        return True

    def loaded_models(self, config: AssistantConfig) -> list[dict[str, Any]]:
        """Models Ollama holds in memory now (``/api/ps``)."""
        data = self.client(config.ollama).request("GET", "/api/ps", timeout=PROBE_TIMEOUT)
        return [
            {
                "name": m.get("name"),
                "size_bytes": m.get("size"),
                "vram_bytes": m.get("size_vram"),
                "expires_at": m.get("expires_at"),
            }
            for m in (data or {}).get("models", [])
            if isinstance(m, dict)
        ]

    # The turn

    def run_turn(self, turn: AgentTurn, cancel: CancelToken) -> Iterator[AgentEvent]:
        config = turn.config.ollama
        model = turn.model or config.model
        if not model:
            raise AgentError(
                "invalid_request", "Choose an Ollama model in the project settings first"
            )
        client = self.client(config)
        version = parse_version(
            str(client.request("GET", "/api/version", timeout=PROBE_TIMEOUT).get("version") or "")
        )
        show = self._show(client, model)
        capabilities = show.get("capabilities")
        model_tools = "tools" in capabilities if isinstance(capabilities, list) else None
        model_ctx = context_length(show)
        num_ctx = min(config.context_tokens, model_ctx) if model_ctx else config.context_tokens
        # Keep a quarter of the window for the reply.
        budget = num_ctx - max(512, num_ctx // 4)
        use_tools = (
            config.tool_calling == "auto"
            and model_tools is not False
            and (version is None or version >= TOOLS_VERSION)
        )
        state = _TurnState(
            client=client,
            model=model,
            options={"num_ctx": num_ctx, "temperature": config.temperature},
            stream_tools=version is None or version >= STREAM_TOOLS_VERSION,
            budget=budget,
            tool_result_chars=max(2000, int(budget * CHARS_PER_TOKEN / 3)),
        )

        yield SessionStarted(provider="ollama", model=model)
        history = [{"role": m.role, "content": m.content} for m in turn.history]
        user = {"role": "user", "content": turn.prompt}
        try:
            if use_tools:
                messages = fit_history(
                    {
                        "role": "system",
                        "content": system_prompt(
                            turn.project_id, tools=True, preferences=turn.preferences
                        ),
                    },
                    history,
                    user,
                    budget,
                )
                try:
                    yield from self._tool_loop(turn, messages, state, cancel)
                    return
                except ToolsUnsupportedError:
                    yield Notice(
                        level="warning",
                        message=f"{model} does not support tool calling. It will see a snapshot "
                        "of the session and cannot change it.",
                    )
            elif config.tool_calling == "auto":
                yield Notice(
                    level="warning",
                    message=f"{model} does not support tool calling. It sees a read-only "
                    "snapshot of the session and can suggest moves, but cannot make them.",
                )
            yield from self._snapshot_turn(turn, history, user, state, cancel)
        except AgentError as exc:
            if cancel.cancelled:
                yield Done(status="cancelled", usage=state.usage())
                return
            yield exc.to_event()
            yield Done(status="failed", usage=state.usage())

    def _snapshot_turn(
        self,
        turn: AgentTurn,
        history: list[dict[str, Any]],
        user: dict[str, Any],
        state: "_TurnState",
        cancel: CancelToken,
    ) -> Iterator[AgentEvent]:
        snapshot = self._snapshot(turn.project_id, state.tool_result_chars)
        system = {
            "role": "system",
            "content": system_prompt(turn.project_id, tools=False, preferences=turn.preferences)
            + "\n\nCurrent state of the project (JSON):\n"
            + snapshot,
        }
        messages = fit_history(system, history, user, state.budget)
        result = yield from self._chat(messages, state, cancel, tools=None)
        if cancel.cancelled:
            yield Done(status="cancelled", usage=state.usage())
            return
        yield AssistantMessage(text=result.content)
        yield Done(status="completed", usage=state.usage())

    def _snapshot(self, project_id: str, limit: int) -> str:
        ctx = self._context(project_id)
        projects = self.registry.call("list_projects", {}, ctx)
        parts: dict[str, Any] = {"projects": projects.get("result")}
        sessions = []
        for project in (projects.get("result") or {}).get("projects", []):
            for session in project.get("sessions", [])[:3]:
                detail = self.registry.call(
                    "get_session", {"project_id": project["id"], "session_id": session["id"]}, ctx
                )
                if detail.get("ok"):
                    sessions.append(detail["result"])
        parts["sessions"] = sessions
        text = json.dumps(parts, separators=(",", ":"))
        return text[:limit] + (" ...[shortened]" if len(text) > limit else "")

    def _tool_loop(
        self,
        turn: AgentTurn,
        messages: list[dict[str, Any]],
        state: "_TurnState",
        cancel: CancelToken,
    ) -> Iterator[AgentEvent]:
        config = turn.config.ollama
        tools = self.registry.ollama_tools()
        tool_names = {t["function"]["name"] for t in tools}
        ctx = self._context(turn.project_id)
        calls_made = 0
        invalid_in_a_row = 0
        seen: dict[str, int] = {}

        for _round in range(config.max_tool_rounds):
            if cancel.cancelled:
                yield Done(status="cancelled", usage=state.usage())
                return
            compact(messages, state.budget)
            result = yield from self._chat(
                messages, state, cancel, tools=tools, tool_names=tool_names
            )
            if cancel.cancelled:
                yield Done(status="cancelled", usage=state.usage())
                return
            if not result.tool_calls:
                yield AssistantMessage(text=result.content)
                yield Done(status="completed", usage=state.usage())
                return

            messages.append(
                {
                    "role": "assistant",
                    "content": result.content,
                    "tool_calls": [
                        {"function": {"name": c.name, "arguments": c.arguments}}
                        for c in result.tool_calls
                    ],
                }
            )
            for call in result.tool_calls:
                if cancel.cancelled:
                    yield Done(status="cancelled", usage=state.usage())
                    return
                if calls_made >= config.max_tool_calls:
                    yield from self._wrap_up(
                        messages,
                        state,
                        cancel,
                        f"The assistant reached the limit of {config.max_tool_calls} tool calls "
                        "for one message.",
                    )
                    return
                calls_made += 1
                outcome = self._run_tool(call, tool_names, ctx, seen)
                arguments = outcome.arguments
                yield ToolCallStarted(call_id=call.call_id, name=call.name, arguments=arguments)
                ok, summary, code = summarize_result(outcome.result)
                yield ToolCallFinished(
                    call_id=call.call_id, name=call.name, ok=ok, summary=summary, error_code=code
                )
                content = json.dumps(outcome.result, separators=(",", ":"))
                if len(content) > state.tool_result_chars:
                    content = content[: state.tool_result_chars] + " ...[shortened]"
                messages.append({"role": "tool", "tool_name": call.name, "content": content})
                invalid_in_a_row = (
                    invalid_in_a_row + 1
                    if code in ("invalid_arguments", "unknown_tool", "repeated_call")
                    else 0
                )
                if invalid_in_a_row >= MAX_INVALID_CALLS_IN_A_ROW:
                    yield ErrorEvent(
                        code="tool_loop_limit",
                        message=f"{state.model} kept sending tool calls Mixsmith could not "
                        "accept. Try rephrasing, or pick a model with better tool support.",
                    )
                    yield Done(status="failed", usage=state.usage())
                    return

        yield from self._wrap_up(
            messages,
            state,
            cancel,
            f"The assistant reached the limit of {config.max_tool_rounds} tool rounds for one "
            "message.",
        )

    def _wrap_up(
        self,
        messages: list[dict[str, Any]],
        state: "_TurnState",
        cancel: CancelToken,
        reason: str,
    ) -> Iterator[AgentEvent]:
        """Stop calling tools and ask for a final answer from what the model has."""
        yield Notice(level="warning", message=reason)
        messages.append(
            {
                "role": "user",
                "content": "Stop using tools now. Answer with what you found so far, and say what "
                "is left to do.",
            }
        )
        compact(messages, state.budget)
        result = yield from self._chat(messages, state, cancel, tools=None)
        if cancel.cancelled:
            yield Done(status="cancelled", usage=state.usage())
            return
        yield AssistantMessage(text=result.content)
        yield Done(status="completed", usage=state.usage())

    @dataclass
    class _Outcome:
        arguments: dict[str, Any]
        result: dict[str, Any]

    def _run_tool(
        self, call: ToolCall, tool_names: set[str], ctx: Any, seen: dict[str, int]
    ) -> "_Outcome":
        try:
            arguments = check_arguments(call, tool_names)
        except ValueError as exc:
            code = "unknown_tool" if call.name not in tool_names else "invalid_arguments"
            return self._Outcome(
                arguments={}, result={"ok": False, "error": {"code": code, "message": str(exc)}}
            )
        signature = f"{call.name}:{json.dumps(arguments, sort_keys=True)}"
        seen[signature] = seen.get(signature, 0) + 1
        if seen[signature] > MAX_IDENTICAL_CALLS:
            return self._Outcome(
                arguments=arguments,
                result={
                    "ok": False,
                    "error": {
                        "code": "repeated_call",
                        "message": "You already made this exact call. Use its result, or "
                        "answer the user.",
                    },
                },
            )
        return self._Outcome(
            arguments=arguments, result=self.registry.call(call.name, arguments, ctx)
        )

    def _chat(
        self,
        messages: list[dict[str, Any]],
        state: "_TurnState",
        cancel: CancelToken,
        tools: list[dict[str, Any]] | None,
        tool_names: set[str] | None = None,
    ) -> Generator[AgentEvent, None, ChatResult]:
        body: dict[str, Any] = {
            "model": state.model,
            "messages": messages,
            "stream": tools is None or state.stream_tools,
            "options": state.options,
        }
        if tools:
            body["tools"] = tools
        result = ChatResult()
        # Hold back text that may be a tool call written as JSON until it is clear.
        held = ""
        holding = bool(tools)
        for chunk in state.client.stream("/api/chat", body, cancel):
            message = chunk.get("message") or {}
            piece = str(message.get("content") or "")
            result.tool_calls += normalize_tool_calls(message.get("tool_calls"))
            if piece:
                result.content += piece
                if holding:
                    held += piece
                    stripped = held.lstrip()
                    if stripped and not stripped.startswith(("{", "[", "`")):
                        holding = False
                        yield TextDelta(text=held)
                        held = ""
                else:
                    yield TextDelta(text=piece)
            if chunk.get("done"):
                result.input_tokens = int(chunk.get("prompt_eval_count") or 0)
                result.output_tokens = int(chunk.get("eval_count") or 0)
        state.input_tokens += result.input_tokens
        state.output_tokens += result.output_tokens
        if tools and not result.tool_calls and tool_names:
            parsed = parse_text_tool_calls(result.content, tool_names)
            if parsed:
                result.tool_calls = parsed
                result.content = ""
                return result
        if held:
            yield TextDelta(text=held)
        return result


@dataclass
class _TurnState:
    client: OllamaClient
    model: str
    options: dict[str, Any]
    stream_tools: bool
    budget: int
    tool_result_chars: int
    input_tokens: int = 0
    output_tokens: int = 0

    def usage(self) -> Usage:
        return Usage(input_tokens=self.input_tokens, output_tokens=self.output_tokens)
