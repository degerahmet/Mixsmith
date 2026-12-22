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


def send(
    client: TestClient, project_id: str, conversation_id: str, text: str
) -> list[dict[str, Any]]:
    """Send a message and return every streamed event."""
    url = f"{conversations_url(project_id)}/{conversation_id}/messages"
    with client.stream("POST", url, json={"content": text}) as response:
        assert response.status_code == 200, response.read()
        assert response.headers["content-type"].startswith("application/x-ndjson")
        return [json.loads(line) for line in response.iter_lines() if line.strip()]


def types(events: list[dict[str, Any]]) -> list[str]:
    return [event["type"] for event in events]
