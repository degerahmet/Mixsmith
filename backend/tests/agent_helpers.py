"""Shared helpers for the agent orchestration tests: a scripted provider, a fresh
orchestrator per test, a project with stems, and polling until an execution rests."""

import json
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.agents import providers
from app.agents.base import (
    AgentError,
    AgentEvent,
    AgentProvider,
    AgentTurn,
    Availability,
    CancelToken,
    ModelCapabilities,
    ModelList,
    ProviderInfo,
    StructuredRequest,
    StructuredResponse,
)
from app.agents.config import AssistantConfig, config_path
from app.agents.orchestrator import AgentOrchestrator, get_orchestrator, set_orchestrator
from app.agents.resources import MemoryStatus, ResourceManager
from tests.audio_signals import noise, sine, write_file
from tests.conftest import TestingSession

RESTING = {"completed", "failed", "cancelled", "awaiting_approval"}

Answer = str | dict[str, Any] | Exception | Callable[[StructuredRequest, CancelToken], str]


class ScriptedProvider(AgentProvider):
    """Answers structured requests from a queue of scripted answers (dicts are sent as
    JSON, exceptions are raised, callables are called). Records every request."""

    def __init__(
        self,
        provider_id: str,
        *,
        available: bool = True,
        structured: bool = True,
        answers: list[Answer] | None = None,
    ) -> None:
        self.info = ProviderInfo(
            id=provider_id,  # type: ignore[arg-type]
            name="Fake Ollama" if provider_id == "ollama" else "Fake Codex",
            inference="local" if provider_id == "ollama" else "cloud",
            summary="Scripted test provider",
            data_notice="Nothing leaves the test.",
        )
        self.available = available
        self.structured = structured
        self.answers: list[Answer] = list(answers or [])
        self.requests: list[StructuredRequest] = []
        self.unloaded: list[str] = []
        self.lock = threading.Lock()

    def check_availability(self, config: AssistantConfig) -> Availability:
        return Availability(
            available=self.available,
            installed=self.available,
            message=None if self.available else f"{self.info.name} is not running",
            checked_at=datetime.now(UTC),
        )

    def list_models(self, config: AssistantConfig) -> ModelList:
        return ModelList(provider=self.info.id, supported=True, models=[])

    def run_turn(self, turn: AgentTurn, cancel: CancelToken) -> Iterator[AgentEvent]:
        raise AssertionError("The orchestrator must not use chat turns")

    def model_capabilities(self, config: AssistantConfig, model: str | None) -> ModelCapabilities:
        if not self.available:
            raise AgentError("not_running", f"{self.info.name} is not running")
        return ModelCapabilities(
            provider=self.info.id,
            model=model or "fake-model",
            installed=True,
            structured_output=self.structured,
            context_length=8192,
        )

    def generate_structured(
        self, request: StructuredRequest, cancel: CancelToken
    ) -> StructuredResponse:
        with self.lock:
            self.requests.append(request)
            if not self.answers:
                raise AgentError("crashed", "The scripted provider has no answer left")
            answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        if callable(answer):
            text = answer(request, cancel)
        elif isinstance(answer, dict):
            text = json.dumps(answer)
        else:
            text = answer
        return StructuredResponse(text=text, model=request.model or "fake-model")

    def unload_model(self, config: AssistantConfig, model: str) -> bool:
        self.unloaded.append(model)
        return True


def plan_answer(
    steps: list[dict[str, Any]],
    *,
    objective: str = "Scripted plan",
    summary: str = "",
    expected: dict[str, Any] | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "objective": objective,
        "summary": summary,
        "steps": [
            {
                "id": step.get("id", f"s{i + 1}"),
                "tool": step["tool"],
                "arguments": step.get("arguments", {}),
                "purpose": step.get("purpose", "test"),
                "depends_on": step.get("depends_on", []),
            }
            for i, step in enumerate(steps)
        ],
    }
    if expected is not None:
        body["expected"] = expected
    return body


def calm_memory() -> MemoryStatus:
    return MemoryStatus(
        total_mb=8192.0,
        available_mb=4096.0,
        swap_used_mb=0.0,
        pressure="normal",
        source="test",
        process_rss_mb=None,
        process_peak_rss_mb=None,
    )


@pytest.fixture
def fakes() -> Iterator[dict[str, ScriptedProvider]]:
    """Scripted Ollama and Codex providers in place of the real ones."""
    config_path().unlink(missing_ok=True)
    local = ScriptedProvider("ollama")
    advanced = ScriptedProvider("codex")
    previous = [providers.set_provider(local), providers.set_provider(advanced)]
    yield {"local": local, "advanced": advanced}
    for provider in previous:
        providers.set_provider(provider)
    providers.clear_cache()
    config_path().unlink(missing_ok=True)


@pytest.fixture
def orchestrator(fakes: dict[str, ScriptedProvider]) -> Iterator[AgentOrchestrator]:
    instance = AgentOrchestrator(
        session_factory=TestingSession,
        # Memory pressure on the test machine must not change routing or slow tests down.
        resources=ResourceManager(probe=calm_memory),
    )
    previous = set_orchestrator(instance)
    yield instance
    instance.shutdown()
    set_orchestrator(previous)


@pytest.fixture
def studio(client: TestClient, tmp_path: Path) -> dict[str, Any]:
    """A project with vocals, drums, and bass stems (2 s each)."""
    body: dict[str, Any] = client.post("/api/projects", json={"name": "Night Song"}).json()
    session_id = body["sessions"][0]["id"]
    stems = {
        "Vocals": sine(440.0, 2.0, amplitude=0.2),
        "Drums": noise(2.0, amplitude=0.2),
        "Bass": sine(80.0, 2.0, amplitude=0.3),
    }
    files = [
        ("files", (f"{name}.wav", write_file(tmp_path / f"{name}.wav", audio).read_bytes()))
        for name, audio in stems.items()
    ]
    response = client.post(f"/api/projects/{body['id']}/sessions/{session_id}/tracks", files=files)
    assert response.status_code == 201, response.text
    body["session_id"] = session_id
    body["tracks"] = {t["name"]: t for t in response.json()["tracks"]}
    return body


def executions_url(project_id: str) -> str:
    return f"/api/projects/{project_id}/agent/executions"


def start(client: TestClient, project_id: str, request: str, **extra: Any) -> dict[str, Any]:
    response = client.post(executions_url(project_id), json={"request": request, **extra})
    assert response.status_code == 202, response.text
    body: dict[str, Any] = response.json()
    return body


def wait_until_rest(
    client: TestClient, project_id: str, execution_id: str, timeout: float = 60.0
) -> dict[str, Any]:
    """Poll until an execution rests and its worker is done. The worker records the last
    event just after the final state, so the state alone does not mean a complete log."""
    deadline = time.monotonic() + timeout
    scheduler = get_orchestrator().scheduler
    while True:
        body: dict[str, Any] = client.get(f"{executions_url(project_id)}/{execution_id}").json()
        if body["state"] in RESTING and not scheduler.is_active(execution_id):
            return body
        if time.monotonic() > deadline:
            raise AssertionError(f"Execution did not settle: {body['state']}")
        time.sleep(0.05)


def run(client: TestClient, project_id: str, request: str, **extra: Any) -> dict[str, Any]:
    body = start(client, project_id, request, **extra)
    return wait_until_rest(client, project_id, body["id"])


def events(client: TestClient, project_id: str, execution_id: str) -> list[dict[str, Any]]:
    response = client.get(f"{executions_url(project_id)}/{execution_id}/events")
    assert response.status_code == 200, response.text
    items: list[dict[str, Any]] = response.json()["events"]
    return items


def event_types(client: TestClient, project_id: str, execution_id: str) -> list[str]:
    return [e["type"] for e in events(client, project_id, execution_id)]


def session_state(client: TestClient, project: dict[str, Any]) -> dict[str, Any]:
    tracks = client.get(
        f"/api/projects/{project['id']}/sessions/{project['session_id']}/tracks"
    ).json()
    sessions = client.get(f"/api/projects/{project['id']}/sessions").json()
    session = next(s for s in sessions if s["id"] == project["session_id"])
    return {"revision": session["revision"], "tracks": {t["name"]: t for t in tracks}}


def configure(client: TestClient, **agent: Any) -> None:
    response = client.patch("/api/agent/config", json=agent)
    assert response.status_code == 200, response.text


def allow_cloud(client: TestClient) -> None:
    response = client.patch("/api/assistant/config", json={"codex": {"cloud_consent": True}})
    assert response.status_code == 200, response.text
    configure(client, allow_cloud_escalation=True)
