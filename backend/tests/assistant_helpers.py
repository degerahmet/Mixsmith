"""Shared helpers for the assistant tests."""

import json
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.agents import providers
from app.agents.config import config_path


@pytest.fixture(autouse=True)
def fresh_assistant_config() -> Iterator[None]:
    config_path().unlink(missing_ok=True)
    providers.clear_cache()
    yield
    config_path().unlink(missing_ok=True)
    providers.clear_cache()


def create_project(client: TestClient, **settings: Any) -> dict[str, Any]:
    response = client.post("/api/projects", json={"name": "Song", "settings": settings})
    assert response.status_code == 201, response.text
    project: dict[str, Any] = client.get(f"/api/projects/{response.json()['id']}").json()
    return project


def conversations_url(project_id: str) -> str:
    return f"/api/projects/{project_id}/assistant/conversations"


def start(
    client: TestClient, project_id: str, conversation_id: str, text: str, **body: Any
) -> dict[str, Any]:
    """Send a message and return the 202 response (message and run)."""
    url = f"{conversations_url(project_id)}/{conversation_id}/messages"
    response = client.post(url, json={"content": text, **body})
    assert response.status_code == 202, response.text
    accepted: dict[str, Any] = response.json()
    return accepted


def follow(client: TestClient, run: dict[str, Any], after: int = 0) -> list[dict[str, Any]]:
    """Read a run's event stream to its end. Each event is {type, seq, **data}."""
    url = f"{conversations_url(run['project_id'])}/{run['conversation_id']}/runs/{run['id']}/events"
    headers = {"Last-Event-ID": str(after)} if after else {}
    events = []
    with client.stream("GET", url, headers=headers) as response:
        assert response.status_code == 200, response.read()
        assert response.headers["content-type"].startswith("text/event-stream")
        for line in response.iter_lines():
            if line.startswith("data: "):
                event = json.loads(line.removeprefix("data: "))
                assert event["run_id"] == run["id"]
                events.append({"type": event["type"], "seq": event["seq"], **event["data"]})
    return events


def send(
    client: TestClient, project_id: str, conversation_id: str, text: str, **body: Any
) -> list[dict[str, Any]]:
    """Send a message, wait for the run to end, and return all its events."""
    return follow(client, start(client, project_id, conversation_id, text, **body)["run"])


def read(client: TestClient, project_id: str, conversation_id: str) -> dict[str, Any]:
    response = client.get(f"{conversations_url(project_id)}/{conversation_id}")
    assert response.status_code == 200, response.text
    detail: dict[str, Any] = response.json()
    return detail


# Progress events most tests do not care about.
NOISE = {
    "run.started",
    "state.changed",
    "skill.selected",
    "context.ready",
    "usage.updated",
    "render.progress",
}


def types(events: list[dict[str, Any]]) -> list[str]:
    return [event["type"] for event in events if event["type"] not in NOISE]
