"""The FastMCP server: tool listing, structured results, errors, scope, and real stdio."""

import asyncio
import os
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from fastmcp import Client
from fastmcp.client.transports import StdioTransport
from fastmcp.exceptions import ToolError

from app.core.config import settings
from app.mcp.server import create_server, parse_scope
from app.tools import ProjectScope
from app.tools.studio import REGISTRY
from tests.audio_signals import sine, write_file
from tests.conftest import TestingSession

BACKEND = Path(__file__).resolve().parents[1]


@pytest.fixture
def project(client: TestClient, tmp_path: Path) -> dict[str, Any]:
    body: dict[str, Any] = client.post("/api/projects", json={"name": "Night Song"}).json()
    session_id = body["sessions"][0]["id"]
    audio = write_file(tmp_path / "v.wav", sine(220.0, 1.0, amplitude=0.3)).read_bytes()
    response = client.post(
        f"/api/projects/{body['id']}/sessions/{session_id}/tracks",
        files=[("files", ("Vocals.wav", audio))],
    )
    assert response.status_code == 201, response.text
    body["session_id"] = session_id
    body["track_id"] = response.json()["tracks"][0]["id"]
    return body


def run(scope: ProjectScope, body: Callable[[Client[Any]], Awaitable[Any]]) -> Any:
    server = create_server(scope, session_factory=TestingSession)

    async def main() -> Any:
        async with Client(server) as client:
            return await body(client)

    return asyncio.run(main())


def test_lists_every_registry_tool_with_schemas_and_hints(project: dict[str, Any]) -> None:
    tools = run(ProjectScope.only(project["id"]), lambda c: c.list_tools())
    by_name = {tool.name: tool for tool in tools}
    assert set(by_name) == set(REGISTRY.names())
    gain = by_name["set_track_gain"]
    assert gain.description and "expected_revision" in gain.description
    assert gain.input_schema["properties"]["gain_db"]["maximum"] == 24.0
    assert gain.output_schema is not None
    assert by_name["analyze_mix"].annotations.read_only_hint is True
    assert by_name["set_track_gain"].annotations.read_only_hint is False
    assert by_name["export_audio"].annotations.open_world_hint is False


def test_calls_return_structured_content(project: dict[str, Any]) -> None:
    pid, sid, tid = project["id"], project["session_id"], project["track_id"]

    async def body(client: Client[Any]) -> tuple[Any, Any]:
        session = await client.call_tool("get_session", {"project_id": pid, "session_id": sid})
        rev = session.structured_content["revision"]
        changed = await client.call_tool(
            "apply_eq",
            {
                "project_id": pid,
                "track_id": tid,
                "expected_revision": rev,
                "bands": [{"frequency_hz": 3000, "gain_db": 2, "q": 1.2}],
            },
        )
        return session.structured_content, changed.structured_content

    session, changed = run(ProjectScope.only(pid), body)
    assert session["tracks"][0]["name"] == "Vocals"
    assert changed["revision"] == session["revision"] + 1
    assert changed["chain"][0]["bands"][0]["frequency_hz"] == 3000


def test_errors_reach_the_client(project: dict[str, Any], client: TestClient) -> None:
    pid, tid = project["id"], project["track_id"]
    other = client.post("/api/projects", json={"name": "Other"}).json()

    async def call(c: Client[Any], name: str, args: dict[str, Any]) -> str:
        with pytest.raises(ToolError) as info:
            await c.call_tool(name, args)
        return str(info.value)

    async def body(c: Client[Any]) -> list[str]:
        return [
            await call(
                c,
                "set_track_gain",
                {"project_id": pid, "track_id": tid, "expected_revision": 999, "gain_db": 1},
            ),
            await call(c, "list_tracks", {"project_id": other["id"], "session_id": 1}),
            await call(
                c,
                "set_track_pan",
                {"project_id": pid, "track_id": tid, "expected_revision": 1, "pan": 5},
            ),
            await call(
                c, "analyze_reference", {"project_id": pid, "file_name": "../../mixsmith.db"}
            ),
        ]

    conflict, forbidden, invalid, traversal = run(ProjectScope.only(pid), body)
    assert conflict.startswith("[conflict]") and "current_revision=" in conflict
    assert forbidden.startswith("[forbidden]")
    assert "pan" in invalid
    assert traversal.startswith("[not_found]")


def test_scope_from_arguments_and_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MIXSMITH_MCP_PROJECTS", raising=False)
    assert parse_scope(["--project", "a", "--project", "b"]) == ProjectScope.only("a", "b")
    assert parse_scope(["--all-projects"]) == ProjectScope.all_projects()
    monkeypatch.setenv("MIXSMITH_MCP_PROJECTS", "c, d")
    assert parse_scope([]) == ProjectScope.only("c", "d")
    monkeypatch.setenv("MIXSMITH_MCP_PROJECTS", "*")
    assert parse_scope([]) == ProjectScope.all_projects()
    monkeypatch.delenv("MIXSMITH_MCP_PROJECTS")
    with pytest.raises(SystemExit):
        parse_scope([])


def test_stdio_transport_end_to_end(project: dict[str, Any]) -> None:
    """Start the server the way Codex CLI does: a child process speaking stdio."""
    env = {
        **os.environ,
        "DATA_DIR": str(settings.data_dir),
        "DATABASE_URL": settings.database_url,
        "MIXSMITH_MCP_PROJECTS": "",
    }
    transport = StdioTransport(
        command=sys.executable,
        args=["-m", "app.mcp", "--project", project["id"]],
        env=env,
        cwd=str(BACKEND),
    )

    async def main() -> tuple[list[str], dict[str, Any]]:
        async with Client(transport) as client:
            tools = [tool.name for tool in await client.list_tools()]
            listed = await client.call_tool("list_projects", {})
            return tools, listed.structured_content

    tools, listed = asyncio.run(main())
    assert set(tools) == set(REGISTRY.names())
    assert [p["id"] for p in listed["projects"]] == [project["id"]]
