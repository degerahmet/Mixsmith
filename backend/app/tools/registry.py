"""A transport-neutral registry of typed studio tools.

Each tool is a ``ToolSpec``: a name, a description, a Pydantic input model (types,
ranges, and descriptions live there), a Pydantic output model, and a plain synchronous
handler that calls ``app.services``. Nothing here knows about MCP or Ollama:

- ``app.mcp.server`` wraps every spec as a FastMCP tool (stdio for Codex CLI).
- An assistant provider (Ollama) reads ``ollama_tools()`` for the model's tool list and
  sends each tool call to ``call()``, which returns plain JSON, errors included.

Every call runs against a ``ToolContext``: a database session factory plus the
``ProjectScope`` of projects this client is allowed to touch.
"""

import logging
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session

from app.services import history

logger = logging.getLogger(__name__)

ErrorCode = Literal[
    "invalid_arguments", "not_found", "forbidden", "conflict", "audio_error", "unknown_tool"
]
ToolCategory = Literal["project", "analysis", "mixing", "mastering", "rendering"]


class ToolCallError(Exception):
    """An expected failure, reported to the caller as a structured error."""

    code: ErrorCode = "invalid_arguments"

    def __init__(self, message: str, **details: Any) -> None:
        super().__init__(message)
        self.message = message
        self.details = details

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, **self.details}


class InvalidArgumentsError(ToolCallError):
    code: ErrorCode = "invalid_arguments"


class NotFoundError(ToolCallError):
    code: ErrorCode = "not_found"


class ForbiddenError(ToolCallError):
    code: ErrorCode = "forbidden"


class ConflictError(ToolCallError):
    code: ErrorCode = "conflict"


class AudioToolError(ToolCallError):
    code: ErrorCode = "audio_error"


class UnknownToolError(ToolCallError):
    code: ErrorCode = "unknown_tool"


@dataclass(frozen=True)
class ProjectScope:
    """Which projects a client may use. ``None`` allows every local project."""

    project_ids: frozenset[str] | None

    @classmethod
    def all_projects(cls) -> "ProjectScope":
        return cls(None)

    @classmethod
    def only(cls, *project_ids: str) -> "ProjectScope":
        return cls(frozenset(project_ids))

    def allows(self, project_id: str) -> bool:
        return self.project_ids is None or project_id in self.project_ids


@dataclass(frozen=True)
class ToolContext:
    session_factory: Callable[[], Session]
    scope: ProjectScope

    @contextmanager
    def db(self) -> Iterator[Session]:
        with self.session_factory() as session:
            yield session


@dataclass(frozen=True)
class ToolSpec[I: BaseModel, O: BaseModel]:
    name: str
    title: str
    description: str
    input_model: type[I]
    output_model: type[O]
    handler: Callable[[ToolContext, I], O]
    # Hints for clients (MCP tool annotations).
    read_only: bool = False
    destructive: bool = False
    idempotent: bool = False
    category: ToolCategory = "project"

    def input_schema(self) -> dict[str, Any]:
        return inline_refs(self.input_model.model_json_schema())

    def output_schema(self) -> dict[str, Any]:
        return inline_refs(self.output_model.model_json_schema(mode="serialization"))


@dataclass
class ToolRegistry:
    _tools: dict[str, ToolSpec[Any, Any]] = field(default_factory=dict)

    def register(self, spec: ToolSpec[Any, Any]) -> None:
        if spec.name in self._tools:
            raise ValueError(f"Tool {spec.name!r} is already registered")
        self._tools[spec.name] = spec

    def specs(self) -> list[ToolSpec[Any, Any]]:
        return list(self._tools.values())

    def names(self) -> list[str]:
        return list(self._tools)

    def subset(self, predicate: Callable[[ToolSpec[Any, Any]], bool]) -> "ToolRegistry":
        """A registry with only the tools for which ``predicate`` is true."""
        return ToolRegistry({name: spec for name, spec in self._tools.items() if predicate(spec)})

    def read_only(self) -> "ToolRegistry":
        return self.subset(lambda spec: spec.read_only)

    def get(self, name: str) -> ToolSpec[Any, Any]:
        try:
            return self._tools[name]
        except KeyError:
            raise UnknownToolError(f"There is no tool named {name!r}", tools=self.names()) from None

    def invoke(self, name: str, arguments: Mapping[str, Any] | None, ctx: ToolContext) -> BaseModel:
        """Validate arguments, run the handler, and return its output model.

        Raises ``ToolCallError`` for anything the caller can fix or should know about.
        """
        spec = self.get(name)
        try:
            parsed = spec.input_model.model_validate(dict(arguments or {}))
        except ValidationError as exc:
            raise InvalidArgumentsError(
                f"Invalid arguments for {name}: {describe_errors(exc)}",
                errors=field_errors(exc),
            ) from exc
        # Whatever a tool changes is an agent edit in the version history.
        with history.source(author="agent"):
            result: BaseModel = spec.handler(ctx, parsed)
        expected: type[BaseModel] = spec.output_model
        if not isinstance(result, expected):
            raise TypeError(f"{name} returned {type(result).__name__}")
        return result

    def call(
        self, name: str, arguments: Mapping[str, Any] | None, ctx: ToolContext
    ) -> dict[str, Any]:
        """Run a tool and return JSON: ``{"ok": true, "result": ...}`` or ``{"ok": false,
        "error": {"code", "message", ...}}``. For LLM providers that feed results back as text.
        """
        try:
            result = self.invoke(name, arguments, ctx)
        except ToolCallError as exc:
            return {"ok": False, "error": exc.to_dict()}
        except Exception:
            logger.exception("Tool %s failed", name)
            return {"ok": False, "error": {"code": "internal_error", "message": "The tool failed"}}
        return {"ok": True, "result": result.model_dump(mode="json")}

    def ollama_tools(self) -> list[dict[str, Any]]:
        """Tool definitions in the format of Ollama's /api/chat ``tools`` field."""
        return [
            {
                "type": "function",
                "function": {
                    "name": spec.name,
                    "description": spec.description,
                    "parameters": spec.input_schema(),
                },
            }
            for spec in self._tools.values()
        ]


def field_errors(exc: ValidationError) -> list[dict[str, str]]:
    return [
        {
            "field": ".".join(str(part) for part in error["loc"]),
            "message": str(error["msg"]).removeprefix("Value error, "),
        }
        for error in exc.errors()
    ]


def describe_errors(exc: ValidationError) -> str:
    return "; ".join(
        f"{item['field']}: {item['message']}" if item["field"] else item["message"]
        for item in field_errors(exc)
    )


def inline_refs(schema: dict[str, Any]) -> dict[str, Any]:
    """Replace ``$ref``s with their ``$defs`` so small models (and MCP clients) see one
    self-contained schema. Pydantic schemas here are not recursive."""
    defs: dict[str, Any] = schema.get("$defs", {})

    def resolve(node: Any) -> Any:
        if isinstance(node, dict):
            ref = node.get("$ref")
            if isinstance(ref, str) and ref.startswith("#/$defs/"):
                target = resolve(defs[ref.removeprefix("#/$defs/")])
                extra = {k: resolve(v) for k, v in node.items() if k != "$ref"}
                return {**target, **extra}
            return {k: resolve(v) for k, v in node.items() if k != "$defs"}
        if isinstance(node, list):
            return [resolve(item) for item in node]
        return node

    result: dict[str, Any] = resolve(schema)
    return result
