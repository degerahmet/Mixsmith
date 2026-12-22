"""The real provider adapters behind the orchestrator: Ollama structured output against a
fake Ollama server, and Codex planning against a fake ``codex`` executable. Both also run
whole executions end to end, with no scripted provider in between."""

import json
import os
import stat
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.agents import codex, providers
from app.agents.base import AgentError, CancelToken, StructuredRequest
from app.agents.codex import CodexProvider
from app.agents.config import AssistantConfig, CodexConfig, OllamaConfig, config_path
from app.agents.ollama import OllamaProvider
from app.agents.orchestrator import AgentOrchestrator, set_orchestrator
from app.agents.planner import draft_schema
from app.agents.resources import ResourceManager
from app.core.config import settings
from tests.agent_helpers import (
    allow_cloud,
    calm_memory,
    plan_answer,
    run,
    session_state,
)
from tests.conftest import TestingSession
from tests.test_assistant_codex import FIXTURES, calls
from tests.test_assistant_ollama import FakeOllama

SCHEMA = draft_schema(["analyze_mix", "set_track_gain"], 5, strict=False)


@pytest.fixture
def real_providers() -> Iterator[None]:
    """The real Ollama and Codex adapters (undo any test replacement)."""
    config_path().unlink(missing_ok=True)
    previous = [providers.set_provider(OllamaProvider()), providers.set_provider(CodexProvider())]
    yield
    for provider in previous:
        providers.set_provider(provider)
    providers.clear_cache()
    config_path().unlink(missing_ok=True)


@pytest.fixture
def ollama_server(real_providers: None) -> Iterator[FakeOllama]:
    fake = FakeOllama()
    fake.models["qwen3:4b"] = {
        "capabilities": ["completion", "tools", "thinking"],
        "context": 40960,
        "family": "qwen3",
        "size": "4.0B",
    }
    yield fake
    fake.stop()


@pytest.fixture
def fake_codex(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, real_providers: None) -> Path:
    """A ``codex`` executable on PATH that runs tests/fixtures/codex/fake_codex.py."""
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


@pytest.fixture
def real_orchestrator(real_providers: None) -> Iterator[AgentOrchestrator]:
    instance = AgentOrchestrator(
        session_factory=TestingSession, resources=ResourceManager(probe=calm_memory)
    )
    previous = set_orchestrator(instance)
    yield instance
    instance.shutdown()
    set_orchestrator(previous)


def structured(config: AssistantConfig, **changes: Any) -> StructuredRequest:
    body: dict[str, Any] = {
        "project_id": "p",
        "system": "Plan.",
        "prompt": "Facts.",
        "schema": SCHEMA,
        "schema_name": "plan",
        "config": config,
    }
    body.update(changes)
    return StructuredRequest(**body)


# Ollama


def test_ollama_structured_output_is_deterministic_and_bounded(ollama_server: FakeOllama) -> None:
    config = AssistantConfig(ollama=OllamaConfig(base_url=ollama_server.url, model="qwen3:4b"))
    ollama_server.replies.append({"content": json.dumps({"objective": "x", "steps": []})})

    response = OllamaProvider().generate_structured(
        structured(config, num_ctx=100_000, max_output_tokens=768, keep_alive="5m"),
        CancelToken(),
    )

    assert json.loads(response.text)["objective"] == "x"
    body = ollama_server.requests[0]
    assert body["model"] == "qwen3:4b"
    assert body["format"] == SCHEMA
    assert body["options"]["temperature"] == 0
    assert body["options"]["seed"] == 0
    # Clamped to what the model supports, and the output is bounded.
    assert body["options"]["num_ctx"] == 40960
    assert body["options"]["num_predict"] == 768
    assert body["keep_alive"] == "5m"
    # A thinking model is asked not to think: only the plan is wanted.
    assert body["think"] is False
    assert response.input_tokens == 100


def test_old_ollama_falls_back_to_json_mode(ollama_server: FakeOllama) -> None:
    ollama_server.version = "0.4.7"
    config = AssistantConfig(ollama=OllamaConfig(base_url=ollama_server.url, model="llama2:7b"))
    caps = OllamaProvider().model_capabilities(config, "llama2:7b")
    assert caps.structured_output is False and caps.notes
    ollama_server.replies.append({"content": "{}"})

    OllamaProvider().generate_structured(structured(config), CancelToken())

    assert ollama_server.requests[0]["format"] == "json"
    assert "think" not in ollama_server.requests[0]


def test_missing_ollama_model_is_reported(ollama_server: FakeOllama) -> None:
    config = AssistantConfig(ollama=OllamaConfig(base_url=ollama_server.url, model="nope:1b"))
    with pytest.raises(AgentError) as error:
        OllamaProvider().generate_structured(structured(config), CancelToken())
    assert error.value.code == "model_not_found"
    assert ollama_server.requests == []


def test_local_execution_end_to_end_with_ollama(
    client: TestClient,
    studio: dict[str, Any],
    ollama_server: FakeOllama,
    real_orchestrator: AgentOrchestrator,
) -> None:
    client.patch("/api/assistant/config", json={"ollama": {"base_url": ollama_server.url}})
    bass = studio["tracks"]["Bass"]["id"]
    plan = plan_answer(
        [{"tool": "set_track_gain", "arguments": {"track_id": bass, "gain_db": -1.5}}]
    )
    ollama_server.replies.append({"content": json.dumps(plan)})

    body = run(client, studio["id"], "Pull the bass back a touch", mode="local")

    assert body["state"] == "completed", body["error"]
    assert body["provider"] == "local" and body["model"] == "qwen3:4b"
    assert session_state(client, studio)["tracks"]["Bass"]["gain_db"] == -1.5
    sent = json.dumps(ollama_server.requests)
    # Only compact facts went to the model: no audio, no file paths.
    assert "RIFF" not in sent and "originals/" not in sent
    assert ollama_server.requests[0]["options"]["num_ctx"] <= 4096  # low_memory profile


# Codex


def codex_config() -> AssistantConfig:
    return AssistantConfig(codex=CodexConfig(cloud_consent=True))


def test_codex_plans_read_only_with_an_output_schema(
    fake_codex: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_CODEX_SCENARIO", "plan")
    monkeypatch.setenv("FAKE_CODEX_PLAN", json.dumps({"objective": "x", "steps": []}))
    strict = draft_schema(["analyze_mix"], 5, strict=True)

    response = CodexProvider().generate_structured(
        structured(
            codex_config(),
            schema=strict,
            read_tools=True,
            scratch_id="abc/../evil",
            timeout_seconds=5,
        ),
        CancelToken(),
    )

    assert json.loads(response.text)["objective"] == "x"
    argv = calls(tmp_path)[0]["argv"]
    joined = " ".join(argv)
    assert "--output-schema" in argv
    assert "read-only" in joined
    assert "--read-only" in joined  # the MCP server offers only read-only tools
    assert "danger" not in joined and "--dangerously" not in joined
    assert json.loads((tmp_path / "plan-schema.json").read_text()) == strict
    # The scratch folder is sanitised and removed afterwards.
    scratch_root = settings.data_dir / "assistant" / "codex"
    assert not any(p.name.startswith("plan-") for p in scratch_root.glob("*"))
    assert ".." not in calls(tmp_path)[0]["cwd"]


def test_codex_failures_become_agent_errors(
    fake_codex: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_CODEX_SCENARIO", "usage_limit")
    with pytest.raises(AgentError) as error:
        CodexProvider().generate_structured(structured(codex_config()), CancelToken())
    assert error.value.code == "rate_limited"


def test_advanced_execution_end_to_end_with_codex(
    client: TestClient,
    studio: dict[str, Any],
    fake_codex: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    real_orchestrator: AgentOrchestrator,
) -> None:
    allow_cloud(client)
    vocals = studio["tracks"]["Vocals"]["id"]
    draft = plan_answer(
        [{"tool": "set_track_gain", "arguments": {"track_id": vocals, "gain_db": 1.0}}]
    )
    # Codex's strict schema carries arguments as a JSON string.
    for step in draft["steps"]:
        step["arguments_json"] = json.dumps(step.pop("arguments"))
    monkeypatch.setenv("FAKE_CODEX_SCENARIO", "plan")
    monkeypatch.setenv("FAKE_CODEX_PLAN", json.dumps(draft))

    body = run(client, studio["id"], "Resolve masking between the vocals and bass", mode="advanced")

    assert body["state"] == "completed", body["error"]
    assert body["provider"] == "advanced"
    assert session_state(client, studio)["tracks"]["Vocals"]["gain_db"] == 1.0
    call = calls(tmp_path)[0]
    assert "--read-only" in " ".join(call["argv"])
    assert "RIFF" not in call["stdin"]
