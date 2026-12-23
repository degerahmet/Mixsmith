"""Codex CLI provider: capability detection, the command it runs, streaming, resume,
errors, and cancellation, against a fake ``codex`` that replays codex-cli 0.162.1.

Set MIXSMITH_LIVE_CODEX=1 to also run one turn against the real, logged-in CLI.
"""

import json
import os
import shutil
import signal
import stat
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.agents import codex
from app.agents.base import AgentTurn, CancelToken
from app.agents.config import AssistantConfig, CodexConfig
from app.core.config import settings
from tests.assistant_helpers import (
    conversations_url,
    create_project,
    follow,
    fresh_assistant_config,  # noqa: F401 - autouse fixture
    read,
    send,
    start,
    types,
)

FIXTURES = Path(__file__).parent / "fixtures" / "codex"


@pytest.fixture
def fake_codex(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A ``codex`` executable on PATH that runs fake_codex.py."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    executable = bin_dir / "codex"
    executable.write_text(
        f"#!{sys.executable}\nimport runpy, sys\n"
        f"sys.argv[0] = {str(FIXTURES / 'fake_codex.py')!r}\n"
        f"runpy.run_path(sys.argv[0], run_name='__main__')\n"
    )
    executable.chmod(executable.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("FAKE_CODEX_STATE", str(tmp_path))
    codex._probe_cache.clear()
    return executable


def calls(tmp_path: Path) -> list[dict[str, Any]]:
    path = tmp_path / "calls.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def allow_cloud(client: TestClient) -> None:
    response = client.patch("/api/assistant/config", json={"codex": {"cloud_consent": True}})
    assert response.status_code == 200, response.text


def codex_conversation(client: TestClient) -> tuple[str, str]:
    project = create_project(client, ai_provider="codex")
    response = client.post(conversations_url(project["id"]), json={})
    assert response.status_code == 201, response.text
    assert response.json()["provider"] == "codex"
    return project["id"], response.json()["id"]


def codex_status(client: TestClient) -> dict[str, Any]:
    overview = client.get("/api/assistant", params={"refresh": True}).json()
    return next(p for p in overview["providers"] if p["info"]["id"] == "codex")


# Parsing the real CLI output


def test_parses_real_0_162_1_help_output() -> None:
    exec_flags = codex.parse_flags((FIXTURES / "exec-help.txt").read_text())
    assert exec_flags >= codex.REQUIRED_EXEC_FLAGS
    assert {"--ignore-user-config", "--disable", "--model", "--ephemeral"} <= exec_flags
    assert "resume" in codex.parse_commands((FIXTURES / "exec-help.txt").read_text())
    resume_flags = codex.parse_flags((FIXTURES / "exec-resume-help.txt").read_text())
    assert resume_flags >= codex.REQUIRED_RESUME_FLAGS
    assert "--sandbox" not in resume_flags  # resume sets the sandbox through -c instead
    assert "models" in codex.parse_commands((FIXTURES / "debug-help.txt").read_text())
    features = codex.parse_features((FIXTURES / "features-list.txt").read_text())
    assert {"shell_tool", "unified_exec", "browser_use", "computer_use"} <= features
    assert "apply_patch_freeform" not in features  # removed features are left out


def test_maps_real_usage_limit_events() -> None:
    mapper = codex.CodexEventMapper(model=None)
    events = []
    for line in (FIXTURES / "usage-limit-events.jsonl").read_text().splitlines():
        events += mapper.feed(json.loads(line))
    assert [e.type for e in events] == ["session_started", "error"]
    assert events[1].code == "rate_limited"  # type: ignore[union-attr]
    assert events[1].retryable  # type: ignore[union-attr]
    assert mapper.failed


def test_classifies_model_errors_from_json_messages() -> None:
    message = json.dumps(
        {
            "type": "error",
            "status": 400,
            "error": {
                "message": "The 'x' model is not supported when using Codex with a ChatGPT "
                "account.",
                "code": "model_not_found",
            },
        }
    )
    code, text, retryable = codex.classify_error(message)
    assert code == "model_not_found"
    assert text.startswith("The 'x' model is not supported")
    assert not retryable


def test_toml_values_are_safe() -> None:
    assert codex.toml_value('a "quoted" \\ path') == '"a \\"quoted\\" \\\\ path"'
    assert codex.toml_value(["-m", "app.mcp"]) == '["-m", "app.mcp"]'
    assert codex.toml_value({"DATA_DIR": "/x"}) == '{DATA_DIR = "/x"}'
    with pytest.raises(ValueError):
        codex.toml_value({"bad key": "x"})


# Availability


def test_not_installed(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", "/nonexistent")
    monkeypatch.setattr(codex, "SEARCH_DIRS", ())
    status = codex_status(client)
    assert status["info"]["inference"] == "cloud"
    assert status["availability"]["installed"] is False
    assert status["availability"]["error_code"] == "not_installed"


def test_configured_path_must_be_a_codex_executable(client: TestClient) -> None:
    response = client.patch("/api/assistant/config", json={"codex": {"executable": "/bin/sh"}})
    assert response.status_code == 200
    status = codex_status(client)
    assert status["availability"]["error_code"] == "not_installed"
    relative = client.patch("/api/assistant/config", json={"codex": {"executable": "codex"}})
    assert relative.status_code == 422


def test_detects_version_login_and_capabilities(client: TestClient, fake_codex: Path) -> None:
    status = codex_status(client)["availability"]
    assert status["installed"] is True
    assert status["version"] == "codex-cli 0.162.1"
    assert status["location"] == str(fake_codex)
    assert status["authenticated"] is True
    assert status["auth_method"] == "chatgpt"
    # Ready, but cloud inference needs the user's consent first.
    assert status["available"] is False
    assert status["error_code"] == "consent_required"
    caps = status["capabilities"]
    for name in (
        "json_events",
        "read_only_sandbox",
        "resume",
        "isolated_config",
        "shell_disabled",
        "model_discovery",
        "tested_version",
        "minimum_version",
    ):
        assert caps[name] is True, name

    allow_cloud(client)
    status = codex_status(client)["availability"]
    assert status["available"] is True
    assert status["message"] is None


def test_api_key_login_is_accepted_without_openai_key_in_mixsmith(
    client: TestClient, fake_codex: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_CODEX_LOGIN", "api_key")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    allow_cloud(client)
    status = codex_status(client)["availability"]
    assert status["available"] is True
    assert status["auth_method"] == "api_key"
    assert "api_key" not in client.get("/api/assistant/config").json()["codex"]


def test_not_logged_in(
    client: TestClient, fake_codex: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_CODEX_LOGIN", "none")
    allow_cloud(client)
    status = codex_status(client)["availability"]
    assert status["error_code"] == "not_authenticated"
    project_id, conversation_id = codex_conversation(client)
    response = client.post(
        f"{conversations_url(project_id)}/{conversation_id}/messages", json={"content": "hi"}
    )
    assert response.status_code == 409
    assert response.json() == {
        "detail": "Codex is not logged in. Run `codex login` in a terminal.",
        "code": "not_authenticated",
    }


def test_old_cli_is_refused(
    client: TestClient, fake_codex: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_CODEX_OLD", "1")
    status = codex_status(client)["availability"]
    assert status["error_code"] == "unsupported_version"
    assert "--json" in status["message"]


def test_untested_newer_version_warns(
    client: TestClient, fake_codex: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_CODEX_VERSION", "codex-cli 0.170.0")
    allow_cloud(client)
    status = codex_status(client)["availability"]
    assert status["available"] is True
    assert status["capabilities"]["tested_version"] is False
    assert "has not been tested" in status["message"]


def test_lists_models_from_the_catalog(client: TestClient, fake_codex: Path) -> None:
    response = client.get("/api/assistant/providers/codex/models")
    assert response.status_code == 200
    body = response.json()
    assert body["supported"] is True
    assert [m["name"] for m in body["models"]] == ["gpt-6.1-terra"]  # hidden ones left out


# The command


def test_command_keeps_the_sandbox_and_scopes_mcp(fake_codex: Path) -> None:
    probe = codex.probe(str(fake_codex))
    turn = AgentTurn(project_id="abc-123", prompt="hi", config=AssistantConfig())
    args = codex.build_command(probe, turn)
    assert args[:2] == [str(fake_codex), "exec"]
    assert args[args.index("--sandbox") + 1] == "read-only"
    assert "--ignore-user-config" in args
    assert "--json" in args
    assert args[-1] == "-"  # prompt on stdin
    overrides = [args[i + 1] for i, a in enumerate(args) if a == "-c"]
    assert 'sandbox_mode="read-only"' in overrides
    assert 'approval_policy="never"' in overrides
    assert 'mcp_servers.mixsmith.args=["-m", "app.mcp", "--project", "abc-123"]' in overrides
    assert any(
        o.startswith(f'mcp_servers.mixsmith.env={{DATA_DIR = "{settings.data_dir}"')
        for o in overrides
    )
    disabled = {args[i + 1] for i, a in enumerate(args) if a == "--disable"}
    assert {"shell_tool", "unified_exec", "browser_use", "computer_use", "plugins"} <= disabled
    assert not any("danger" in a for a in args)


def test_resume_command_uses_the_thread_id(fake_codex: Path) -> None:
    probe = codex.probe(str(fake_codex))
    turn = AgentTurn(
        project_id="p",
        prompt="hi",
        config=AssistantConfig(),
        provider_session_id="01a29f3c-d284-7ee1-87b3-0959ae8f2b73",
    )
    args = codex.build_command(probe, turn)
    assert args[1:3] == ["exec", "resume"]
    assert "--sandbox" not in args  # not a resume flag; -c sandbox_mode keeps it read-only
    assert 'sandbox_mode="read-only"' in args
    assert args[-2:] == ["01a29f3c-d284-7ee1-87b3-0959ae8f2b73", "-"]
    turn.provider_session_id = "--dangerously-bypass-approvals-and-sandbox"
    with pytest.raises(Exception, match="not valid"):
        codex.build_command(probe, turn)


def test_model_choice_is_passed(fake_codex: Path) -> None:
    probe = codex.probe(str(fake_codex))
    config = AssistantConfig(codex=CodexConfig(model="gpt-6.1-terra"))
    args = codex.build_command(probe, AgentTurn(project_id="p", prompt="x", config=config))
    assert args[args.index("--model") + 1] == "gpt-6.1-terra"


# Turns through the API


def test_consent_is_required_before_a_turn(client: TestClient, fake_codex: Path) -> None:
    project_id, conversation_id = codex_conversation(client)
    response = client.post(
        f"{conversations_url(project_id)}/{conversation_id}/messages", json={"content": "hi"}
    )
    assert response.status_code == 409
    assert response.json()["code"] == "consent_required"
    assert calls(fake_codex.parent.parent) == []  # Codex never ran


def test_streams_a_turn_and_resumes_the_thread(client: TestClient, fake_codex: Path) -> None:
    state = fake_codex.parent.parent
    allow_cloud(client)
    project_id, conversation_id = codex_conversation(client)

    events = send(client, project_id, conversation_id, "Is the vocal loud enough?")
    assert types(events) == [
        "tool.started",
        "tool.completed",
        "message.delta",
        "message.completed",
        "run.completed",
    ]
    thread_id = "01a29f3c-d284-7ee1-87b3-0959ae8f2b73"
    by_type = {event["type"]: event for event in events}
    assert by_type["run.started"]["inference"] == "cloud"
    assert by_type["tool.started"]["name"] == "get_session"
    assert by_type["message.completed"]["text"] == "The vocal sits 2 dB low."
    assert events[-1]["usage"] == {"input_tokens": 1200, "output_tokens": 40}

    first = calls(state)[0]
    # Codex runs in a scratch folder with nothing but the skills, never in the workspace.
    workdir = Path(first["cwd"]).resolve()
    assert workdir == (settings.data_dir / "assistant" / "codex" / conversation_id).resolve()
    assert settings.projects_dir.resolve() not in workdir.parents
    files = [p.relative_to(workdir) for p in workdir.rglob("*") if p.is_file()]
    assert files and all(f.parts[:2] == (".agents", "skills") for f in files)
    assert project_id in first["stdin"] and "Is the vocal loud enough?" in first["stdin"]
    assert "Never ask the user to upload or send audio" in first["stdin"]
    # The MCP server gets the run's tools and limits: this was a question, so no changes.
    config = next(a for a in first["argv"] if a.startswith("mcp_servers.mixsmith.args="))
    assert "--max-calls" in config and "--session" in config and "get_session" in config
    assert "set_track_gain" not in config

    stored = read(client, project_id, conversation_id)
    assert [m["role"] for m in stored["messages"]] == ["user", "assistant"]
    assert stored["messages"][1]["status"] == "completed"
    assert stored["messages"][1]["tool_calls"][0]["name"] == "get_session"
    assert stored["title"] == "Is the vocal loud enough?"

    events = send(client, project_id, conversation_id, "And now?")
    assert events[-2]["text"] == "Resumed: the mix looks balanced."
    # Codex reported 3000 and 95 for the whole thread; this reply is the difference.
    assert events[-1]["usage"] == {"input_tokens": 1800, "output_tokens": 55}
    second = calls(state)[1]
    assert second["argv"][:2] == ["exec", "resume"]
    assert thread_id in second["argv"]
    # The thread already has the instructions; the project state is sent fresh.
    assert "Never ask the user to upload" not in second["stdin"]
    assert "Current state of the project" in second["stdin"]
    assert second["stdin"].endswith("And now?")

    detail = client.get(f"{conversations_url(project_id)}/{conversation_id}").json()
    assert len(detail["messages"]) == 4
    assert [m["input_tokens"] for m in detail["messages"]] == [None, 1200, None, 1800]
    assert detail["running"] is False


def test_usage_limit_is_a_structured_error(
    client: TestClient, fake_codex: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_CODEX_SCENARIO", "usage_limit")
    allow_cloud(client)
    project_id, conversation_id = codex_conversation(client)
    events = send(client, project_id, conversation_id, "hi")
    assert types(events) == ["run.failed"]
    error = events[-1]["error"]
    assert error["code"] == "rate_limited"
    assert error["message"].startswith("You\u2019ve hit your usage limit")
    detail = client.get(f"{conversations_url(project_id)}/{conversation_id}").json()
    assert detail["messages"][1]["error"]["code"] == "rate_limited"


def test_crash_reports_stderr(
    client: TestClient, fake_codex: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_CODEX_SCENARIO", "crash")
    allow_cloud(client)
    project_id, conversation_id = codex_conversation(client)
    events = send(client, project_id, conversation_id, "hi")
    assert types(events) == ["run.failed"]
    assert "something broke inside codex" in events[-1]["error"]["message"]


def test_cancel_kills_codex_and_its_children(
    client: TestClient, fake_codex: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_CODEX_SCENARIO", "hang")
    state = fake_codex.parent.parent
    allow_cloud(client)
    project_id, conversation_id = codex_conversation(client)
    url = f"{conversations_url(project_id)}/{conversation_id}"
    run = start(client, project_id, conversation_id, "hi")["run"]
    deadline = time.monotonic() + 20
    while not (state / "child.pid").exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert client.get(url).json()["running"] is True
    busy = client.post(f"{url}/messages", json={"content": "again"})
    assert busy.status_code == 409

    started = time.monotonic()
    assert client.post(f"{url}/cancel").json() == {"cancelled": True}
    assert follow(client, run)[-1]["type"] == "run.cancelled"
    assert time.monotonic() - started < 10

    child = int((state / "child.pid").read_text())
    for _ in range(50):
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            break
        time.sleep(0.1)
    else:
        os.kill(child, signal.SIGKILL)
        pytest.fail("Codex's child process survived the cancel")
    assert client.get(url).json()["messages"][-1]["status"] == "cancelled"
    assert client.post(f"{url}/cancel").json() == {"cancelled": False}


def test_turn_timeout(fake_codex: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_CODEX_SCENARIO", "hang")
    config = AssistantConfig(codex=CodexConfig(cloud_consent=True, turn_timeout_seconds=30))
    turn = AgentTurn(project_id="p", prompt="hi", config=config, conversation_id="t" * 32)
    provider = codex.CodexProvider()
    token = CancelToken()
    threading.Timer(1.0, lambda: token.cancel("timeout")).start()
    events = list(provider.run_turn(turn, token))
    assert [e.type for e in events][-2:] == ["error", "done"]
    assert events[-2].code == "timeout"  # type: ignore[union-attr]


@pytest.mark.skipif(
    os.environ.get("MIXSMITH_LIVE_CODEX") != "1" or shutil.which("codex") is None,
    reason="Set MIXSMITH_LIVE_CODEX=1 to run against the real Codex CLI (uses your quota)",
)
def test_live_codex_turn(client: TestClient) -> None:
    codex._probe_cache.clear()
    allow_cloud(client)
    status = codex_status(client)["availability"]
    assert status["available"], status["message"]
    project_id, conversation_id = codex_conversation(client)
    events = send(
        client,
        project_id,
        conversation_id,
        "Call get_session for this project's first session, then tell me its name.",
    )
    assert events[-1]["type"] == "run.completed", events
    assert any(e["type"] == "tool.started" for e in events), events


def test_codex_mcp_config_starts_the_scoped_server(client: TestClient) -> None:
    """Start the MCP server exactly as the Codex overrides describe it, over stdio, and
    call a tool: this is the connection Codex makes, minus the model."""
    import asyncio

    from fastmcp import Client
    from fastmcp.client.transports import StdioTransport

    project = create_project(client)
    other = create_project(client)
    overrides = dict(codex.config_overrides(project["id"]))
    prefix = "mcp_servers.mixsmith"
    env = {**overrides[f"{prefix}.env"], "PATH": os.environ.get("PATH", "")}
    transport = StdioTransport(
        command=overrides[f"{prefix}.command"],
        args=overrides[f"{prefix}.args"],
        env=env,
        cwd=overrides[f"{prefix}.cwd"],
    )

    async def run() -> tuple[set[str], Any, Any]:
        async with Client(transport) as mcp:
            names = {tool.name for tool in await mcp.list_tools()}
            listed = await mcp.call_tool("list_projects", {})
            refused = await mcp.call_tool(
                "get_session",
                {"project_id": other["id"], "session_id": other["sessions"][0]["id"]},
                raise_on_error=False,
            )
            return names, listed, refused

    names, listed, refused = asyncio.run(run())
    assert {"get_session", "set_track_gain", "apply_eq", "export_audio"} <= names
    ids = [p["id"] for p in listed.structured_content["projects"]]
    assert ids == [project["id"]]  # only the conversation's project is visible
    assert refused.is_error
