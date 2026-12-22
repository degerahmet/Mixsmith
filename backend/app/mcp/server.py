"""FastMCP server exposing the studio tools to external agents such as Codex CLI.

Every tool comes from ``app.tools.studio.REGISTRY``, so the MCP server, the REST API,
and the assistant providers share one engine and one set of services. The server runs
locally over stdio: the agent starts it as a child process and talks JSON-RPC on
stdin/stdout. Logs go to stderr, never stdout.

Access is limited to the projects named on the command line (``--project``, repeatable)
or in ``MIXSMITH_MCP_PROJECTS`` (comma-separated ids). ``--all-projects`` (or ``*``)
opens every local project. With neither, the server refuses to start.

    mixsmith-mcp --project 3f2a...        # or: python -m app.mcp --project 3f2a...
"""

import argparse
import logging
import os
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import anyio.to_thread
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.tools.base import Tool, ToolResult
from mcp_types import ToolAnnotations
from pydantic import PrivateAttr
from sqlalchemy.orm import Session

from app.agents.toolbox import Toolbox
from app.core.config import APP_NAME, APP_VERSION
from app.tools.registry import ProjectScope, ToolCallError, ToolContext, ToolRegistry, ToolSpec

logger = logging.getLogger(__name__)

PROJECTS_ENV = "MIXSMITH_MCP_PROJECTS"

INSTRUCTIONS = """\
Mixsmith is a local mixing and mastering studio. Workflow:
1. list_projects, then get_session to read tracks, effect chains, and the session revision.
2. Analyze (analyze_track, analyze_mix, detect_frequency_masking, analyze_reference).
3. Change mixer settings or effect chains, passing expected_revision; each result returns the
   new revision to use next. A conflict means someone else changed the session: read it again.
4. render_preview to listen and measure, compare_audio_versions and get_mastering_metrics to
   check against the project's loudness target, then export_audio.
5. To master: create_mastering_session, adjust the chain or targets if needed,
   render_master_preview (evaluated for you), compare_master_versions, and export_master once
   the user has listened and asked for a file.
Original audio is never modified, and nothing can be deleted through these tools."""


class RegistryTool(Tool):
    """A FastMCP tool backed by a registry spec. Runs the sync handler on a worker thread."""

    _spec: ToolSpec[Any, Any] = PrivateAttr()
    _registry: ToolRegistry = PrivateAttr()
    _context: ToolContext = PrivateAttr()
    _toolbox: Toolbox | None = PrivateAttr(default=None)

    @classmethod
    def build(
        cls,
        spec: ToolSpec[Any, Any],
        registry: ToolRegistry,
        context: ToolContext,
        toolbox: Toolbox | None = None,
    ) -> "RegistryTool":
        tool = cls(
            name=spec.name,
            title=spec.title,
            description=spec.description,
            parameters=spec.input_schema(),
            output_schema=spec.output_schema(),
            annotations=ToolAnnotations(
                title=spec.title,
                read_only_hint=spec.read_only,
                destructive_hint=spec.destructive,
                idempotent_hint=spec.idempotent,
                # Only the local workspace is touched; nothing reaches the internet.
                open_world_hint=False,
            ),
        )
        tool._spec = spec
        tool._registry = registry
        tool._context = context
        tool._toolbox = toolbox
        return tool

    async def run(self, arguments: dict[str, Any]) -> ToolResult:
        if self._toolbox is not None:
            outcome = await anyio.to_thread.run_sync(self._toolbox.call, self._spec.name, arguments)
            if not outcome.get("ok"):
                error = outcome["error"]
                raise ToolError(f"[{error.get('code')}] {error.get('message')}")
            return ToolResult(structured_content=outcome["result"])
        try:
            result = await anyio.to_thread.run_sync(
                self._registry.invoke, self._spec.name, arguments, self._context
            )
        except ToolCallError as exc:
            raise ToolError(_error_text(exc)) from exc
        payload = result.model_dump(mode="json")
        return ToolResult(structured_content=payload)


def _error_text(exc: ToolCallError) -> str:
    details = exc.to_dict()
    extra = ", ".join(
        f"{key}={value}"
        for key, value in details.items()
        if key not in ("code", "message", "errors")
    )
    return f"[{exc.code}] {exc.message}" + (f" ({extra})" if extra else "")


def create_server(
    scope: ProjectScope,
    *,
    session_factory: Callable[[], Session] | None = None,
    registry: ToolRegistry | None = None,
    toolbox: Toolbox | None = None,
) -> FastMCP:
    if session_factory is None:
        from app.db.session import SessionLocal

        session_factory = SessionLocal
    if registry is None:
        from app.tools.studio import REGISTRY

        registry = REGISTRY
    context = ToolContext(session_factory=session_factory, scope=scope)
    server = FastMCP(
        name=APP_NAME,
        instructions=INSTRUCTIONS,
        version=APP_VERSION,
        # Unexpected exceptions return a generic message instead of internals.
        mask_error_details=True,
    )
    for spec in registry.specs():
        server.add_tool(RegistryTool.build(spec, registry, context, toolbox))
    return server


@dataclass(frozen=True)
class ServerOptions:
    scope: ProjectScope
    read_only: bool = False
    # Expose only these tools, with the assistant's guard rails (call limit, safe ranges,
    # no duplicate changes). Set by Mixsmith when it starts the server for an assistant.
    tools: tuple[str, ...] | None = None
    max_calls: int | None = None
    session_id: int | None = None


def parse_scope(argv: Sequence[str] | None = None) -> ProjectScope:
    return parse_options(argv).scope


def parse_options(argv: Sequence[str] | None = None) -> ServerOptions:
    """What the command line allows this server to do."""
    parser = argparse.ArgumentParser(
        prog="mixsmith-mcp",
        description="Mixsmith MCP server (stdio). Exposes mixing tools for the given projects.",
    )
    parser.add_argument(
        "--project",
        action="append",
        default=[],
        metavar="ID",
        help="Project id the agent may use. Repeat for several.",
    )
    parser.add_argument(
        "--all-projects", action="store_true", help="Allow every project in DATA_DIR."
    )
    parser.add_argument(
        "--read-only",
        action="store_true",
        help="Expose only tools that change nothing (analysis, reading sessions and renders).",
    )
    parser.add_argument(
        "--tools",
        metavar="NAMES",
        help="Comma-separated tool names to expose, with the assistant's guard rails.",
    )
    parser.add_argument(
        "--max-calls", type=int, metavar="N", help="Refuse tool calls after N (with --tools)."
    )
    parser.add_argument(
        "--session", type=int, metavar="ID", help="Default session id (with --tools)."
    )
    args = parser.parse_args(argv)
    from_env = [p.strip() for p in os.environ.get(PROJECTS_ENV, "").split(",") if p.strip()]
    ids = [*args.project, *from_env]
    tools = None
    if args.tools is not None:
        tools = tuple(name.strip() for name in args.tools.split(",") if name.strip())
        if len(ids) != 1 or args.all_projects:
            parser.error("--tools needs exactly one --project")

    def options(scope: ProjectScope) -> ServerOptions:
        return ServerOptions(scope, bool(args.read_only), tools, args.max_calls, args.session)

    if args.all_projects or "*" in ids:
        return options(ProjectScope.all_projects())
    if not ids:
        parser.error(
            f"name the projects the agent may use with --project ID (or {PROJECTS_ENV}), "
            "or pass --all-projects"
        )
    return options(ProjectScope.only(*ids))


def _warn_unknown(scope: ProjectScope) -> None:
    if scope.project_ids is None:
        return
    from sqlalchemy import select

    from app.db.session import SessionLocal
    from app.models import Project

    with SessionLocal() as db:
        known = set(db.scalars(select(Project.id).where(Project.id.in_(scope.project_ids))))
    for project_id in sorted(scope.project_ids - known):
        logger.warning(
            "Project %s does not exist (yet); its tools will return not found", project_id
        )


def main(argv: Sequence[str] | None = None) -> None:
    # stdout carries the protocol, so every log line goes to stderr.
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="%(levelname)s %(message)s")
    options = parse_options(argv)
    scope = options.scope
    from app.core.config import settings
    from app.tools.studio import REGISTRY

    logger.info(
        "Mixsmith MCP server, data folder %s%s",
        settings.data_dir,
        " (read-only tools)" if options.read_only else "",
    )
    _warn_unknown(scope)
    registry = REGISTRY.read_only() if options.read_only else REGISTRY
    toolbox = None
    if options.tools is not None and scope.project_ids is not None:
        from app.db.session import SessionLocal

        toolbox = Toolbox(
            registry,
            SessionLocal,
            project_id=next(iter(scope.project_ids)),
            session_id=options.session_id,
            allowed=options.tools,
            max_calls=options.max_calls,
        )
        registry = toolbox.registry
    server = create_server(scope, registry=registry, toolbox=toolbox)
    try:
        server.run(transport="stdio", show_banner=False)
    finally:
        from app.services import jobs

        jobs.shutdown()


if __name__ == "__main__":
    main()
