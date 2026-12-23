"""Assistant runs from message to accepted change, with a scripted provider that uses the
run's real tools on real audio."""

import hashlib
import json
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.agents import providers
from app.agents.base import (
    AgentError,
    AgentEvent,
    AgentTurn,
    AssistantMessage,
    CancelToken,
    Done,
    ErrorEvent,
    TextDelta,
    ToolCallFinished,
    ToolCallStarted,
)
from app.agents.ollama import summarize_result
from app.agents.resources import ResourceManager
from app.agents.runtime import ConversationRuntime, _Run, set_runtime
from app.core.config import settings
from app.models import AgentRun
from tests.agent_helpers import ScriptedProvider, calm_memory, session_state
from tests.assistant_helpers import (
    conversations_url,
    follow,
    fresh_assistant_config,  # noqa: F401 - autouse fixture
    read,
    send,
    start,
    types,
)
from tests.conftest import TestingSession

Step = str | tuple[str, dict[str, Any]] | Exception | Callable[[CancelToken], None]


class ChatProvider(ScriptedProvider):
    """Each turn plays the next script: text is said, (tool, arguments) is called through
    the run's toolbox, an exception becomes an error event, a callable is called."""

    def __init__(self, provider_id: str) -> None:
        super().__init__(provider_id)
        self.scripts: list[list[Step]] = []
        self.turns: list[AgentTurn] = []

    def run_turn(self, turn: AgentTurn, cancel: CancelToken) -> Iterator[AgentEvent]:
        self.turns.append(turn)
        assert turn.toolbox is not None
        for number, step in enumerate(self.scripts.pop(0) if self.scripts else ["ok"]):
            if cancel.cancelled:
                yield Done(status="cancelled")
                return
            if isinstance(step, Exception):
                assert isinstance(step, AgentError)
                yield ErrorEvent(code=step.code, message=step.message, retryable=step.retryable)
                yield Done(status="failed")
                return
            if isinstance(step, str):
                yield TextDelta(text=step)
                yield AssistantMessage(text=step)
            elif isinstance(step, tuple):
                name, arguments = step
                call_id = f"{len(self.turns)}-{number}"
                yield ToolCallStarted(call_id=call_id, name=name, arguments=arguments)
                ok, summary, code = summarize_result(turn.toolbox.call(name, arguments))
                yield ToolCallFinished(
                    call_id=call_id, name=name, ok=ok, summary=summary, error_code=code
                )
            else:
                step(cancel)
        yield Done(status="cancelled" if cancel.cancelled else "completed")


@pytest.fixture
def provider(client: TestClient) -> Iterator[ChatProvider]:
    fake = ChatProvider("ollama")
    previous = providers.set_provider(fake)
    runtime = ConversationRuntime(
        session_factory=TestingSession, resources=ResourceManager(probe=calm_memory)
    )
    old = set_runtime(runtime)
    yield fake
    runtime.shutdown()
    set_runtime(old)
    providers.set_provider(previous)
    providers.clear_cache()


@pytest.fixture
def chat(client: TestClient, provider: ChatProvider, studio: dict[str, Any]) -> str:
    response = client.post(conversations_url(studio["id"]), json={"provider": "ollama"})
    assert response.status_code == 201, response.text
    conversation_id: str = response.json()["id"]
    return conversation_id


def run_url(run: dict[str, Any]) -> str:
    return f"{conversations_url(run['project_id'])}/{run['conversation_id']}/runs/{run['id']}"


def originals(project_id: str) -> dict[str, str]:
    folder = settings.projects_dir / project_id / "originals"
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in Path(folder).iterdir()}


def vocal_cut(studio: dict[str, Any], gain: float = -2.0) -> list[Step]:
    vocals = studio["tracks"]["Vocals"]["id"]
    return [
        ("analyze_track", {"track_id": vocals}),
        ("set_track_gain", {"track_id": vocals, "gain_db": gain}),
        "I lowered the vocals. Please listen and tell me if it sits better.",
    ]


# Changes, previews, decisions


def test_change_is_previewed_measured_and_accepted(
    client: TestClient, provider: ChatProvider, studio: dict[str, Any], chat: str
) -> None:
    before = originals(studio["id"])
    provider.scripts = [vocal_cut(studio)]
    run = start(client, studio["id"], chat, "Turn the vocals down a little")["run"]
    events = follow(client, run)
    assert types(events) == [
        "tool.started",
        "tool.completed",
        "tool.started",
        "tool.completed",
        "message.delta",
        "message.completed",
        "render.started",
        "render.completed",
        "render.started",
        "render.completed",
        "evaluation.completed",
        "preview.ready",
        "run.completed",
    ]
    assert [e["seq"] for e in events] == sorted({e["seq"] for e in events})
    states = [e["state"] for e in events if e["type"] == "state.changed"]
    assert states[0] == "preparing_context"
    assert {"planning", "analyzing", "executing_tool", "rendering", "evaluating"} <= set(states)
    assert events[-1]["state"] == "awaiting_review"

    info = client.get(run_url(run)).json()
    preview = info["preview"]
    assert info["state"] == "awaiting_review" and info["can_undo"] is True
    assert preview["changes"] == ["Vocals: fader to -2 dB"]
    assert [t["name"] for t in preview["affected_tracks"]] == ["Vocals"]
    assert preview["before"]["integrated_lufs"] > preview["after"]["integrated_lufs"]
    for side in ("before", "after"):
        render_id = preview[f"{side}_render_id"]
        audio = client.get(f"/api/projects/{studio['id']}/renders/{render_id}/file")
        assert audio.status_code == 200 and audio.content
    assert originals(studio["id"]) == before

    accepted = client.post(f"{run_url(run)}/accept").json()
    assert accepted["decision"] == "accepted" and accepted["state"] == "completed"
    assert session_state(client, studio)["tracks"]["Vocals"]["gain_db"] == -2.0


def test_section_change_names_its_tracks_and_is_previewed_there(
    client: TestClient, provider: ChatProvider, studio: dict[str, Any], chat: str
) -> None:
    vocals = studio["tracks"]["Vocals"]["id"]
    level = {"track_ids": [vocals], "start_seconds": 1, "end_seconds": 2, "gain_db": -3}
    provider.scripts = [[("set_section_level", level), "The vocals are lower there."]]
    run = start(client, studio["id"], chat, "Turn the vocals down from 0:01 to 0:02")["run"]
    follow(client, run)
    preview = client.get(run_url(run)).json()["preview"]
    assert preview["changes"] == ["Vocals: -3 dB in 1 to 2 s"]
    assert [t["name"] for t in preview["affected_tracks"]] == ["Vocals"]
    client.post(f"{run_url(run)}/reject")
    assert session_state(client, studio)["tracks"]["Vocals"]["automation"] == []

    # In a long song, the preview starts a little before the changed part.
    facts: Any = SimpleNamespace(duration_seconds=200.0, song={"sections": {"Chorus": [60, 90]}})
    for arguments, expected in (
        ({"section": "chorus"}, 55.0),
        ({"start_seconds": 2, "end_seconds": 9}, 0.0),
        ({"start_seconds": 195, "end_seconds": 200}, 180.0),
    ):
        changes = [{"tool": "set_section_level", "arguments": arguments}]
        fake: Any = SimpleNamespace(changes=changes)
        assert _Run.preview_start(fake, facts, 20.0) == expected
    middle: Any = SimpleNamespace(changes=[])
    assert _Run.preview_start(middle, facts, 20.0) == 90.0


def test_reject_restores_the_mixer(
    client: TestClient, provider: ChatProvider, studio: dict[str, Any], chat: str
) -> None:
    provider.scripts = [vocal_cut(studio)]
    run = start(client, studio["id"], chat, "Turn the vocals down a little")["run"]
    follow(client, run)
    rejected = client.post(f"{run_url(run)}/reject").json()
    assert rejected["decision"] == "rejected" and rejected["can_undo"] is False
    assert session_state(client, studio)["tracks"]["Vocals"]["gain_db"] == 0.0
    # Rejecting twice changes nothing more.
    revision = session_state(client, studio)["revision"]
    assert client.post(f"{run_url(run)}/reject").status_code == 200
    assert session_state(client, studio)["revision"] == revision
    assert client.post(f"{run_url(run)}/accept").status_code == 409


def test_reject_never_undoes_the_users_own_edit(
    client: TestClient, provider: ChatProvider, studio: dict[str, Any], chat: str
) -> None:
    provider.scripts = [vocal_cut(studio)]
    run = start(client, studio["id"], chat, "Turn the vocals down a little")["run"]
    follow(client, run)
    drums = studio["tracks"]["Drums"]["id"]
    client.patch(f"/api/projects/{studio['id']}/tracks/{drums}", json={"pan": 0.3})
    assert client.get(run_url(run)).json()["can_undo"] is False
    response = client.post(f"{run_url(run)}/reject")
    assert response.status_code == 409
    assert session_state(client, studio)["tracks"]["Drums"]["pan"] == 0.3


def test_edit_during_the_run_blocks_undo(
    client: TestClient, provider: ChatProvider, studio: dict[str, Any], chat: str
) -> None:
    vocals, drums = studio["tracks"]["Vocals"]["id"], studio["tracks"]["Drums"]["id"]

    def user_edit(_: CancelToken) -> None:
        client.patch(f"/api/projects/{studio['id']}/tracks/{drums}", json={"pan": 0.3})

    provider.scripts = [
        [
            ("set_track_gain", {"track_id": vocals, "gain_db": -1}),
            user_edit,
            ("set_track_gain", {"track_id": vocals, "gain_db": -2}),
            ("get_session", {}),
            ("set_track_gain", {"track_id": vocals, "gain_db": -2}),
            "Done.",
        ]
    ]
    run = start(client, studio["id"], chat, "Turn the vocals down")["run"]
    events = follow(client, run)
    failed = [e for e in events if e["type"] == "tool.failed"]
    assert [e["error_code"] for e in failed] == ["conflict"]
    assert client.get(run_url(run)).json()["can_undo"] is False
    assert client.post(f"{run_url(run)}/reject").status_code == 409


def test_undo_in_words_needs_no_model(
    client: TestClient, provider: ChatProvider, studio: dict[str, Any], chat: str
) -> None:
    provider.scripts = [vocal_cut(studio)]
    send(client, studio["id"], chat, "Turn the vocals down a little")
    events = send(client, studio["id"], chat, "Undo that")
    assert "Undone: Vocals: fader to -2 dB" in events[-2]["text"]
    assert len(provider.turns) == 1
    assert session_state(client, studio)["tracks"]["Vocals"]["gain_db"] == 0.0


def test_bad_result_gets_one_bounded_correction(
    client: TestClient, provider: ChatProvider, studio: dict[str, Any], chat: str
) -> None:
    ids = {name: t["id"] for name, t in studio["tracks"].items()}
    loud: list[Step] = [("set_track_gain", {"track_id": i, "gain_db": 6}) for i in ids.values()]
    louder: list[Step] = [
        ("apply_saturation", {"track_id": ids["Drums"], "drive_db": 1}),
        "Changed again.",
    ]
    provider.scripts = [[*loud, "Louder."], louder, louder, louder, louder]
    run = start(client, studio["id"], chat, "Raise the level of all tracks")["run"]
    events = follow(client, run)
    checks = [e["passed"] for e in events if e["type"] == "evaluation.completed"]
    info = client.get(run_url(run)).json()
    assert 1 <= len(provider.turns) <= 3
    assert len(checks) == info["iterations"] <= 3
    if not checks[0]:
        assert "technical problem" in provider.turns[1].prompt


# Questions


def test_question_changes_and_renders_nothing(
    client: TestClient, provider: ChatProvider, studio: dict[str, Any], chat: str
) -> None:
    vocals = studio["tracks"]["Vocals"]["id"]
    revision = session_state(client, studio)["revision"]
    provider.scripts = [
        [("set_track_gain", {"track_id": vocals, "gain_db": -3}), "Three tracks."],
    ]
    events = send(client, studio["id"], chat, "What tracks are in this session?")
    assert [e["error_code"] for e in events if e["type"] == "tool.failed"] == ["unknown_tool"]
    assert not any(t.startswith("render.") for t in types(events))
    assert events[-1]["state"] == "completed"
    assert session_state(client, studio)["revision"] == revision


def test_ambiguous_track_is_asked_about(
    client: TestClient, provider: ChatProvider, studio: dict[str, Any], chat: str
) -> None:
    for name, new in (("Drums", "Guitar left"), ("Bass", "Guitar right")):
        track_id = studio["tracks"][name]["id"]
        response = client.patch(
            f"/api/projects/{studio['id']}/tracks/{track_id}", json={"name": new}
        )
        assert response.status_code == 200, response.text
    events = send(client, studio["id"], chat, "Turn the guitar down")
    assert "Guitar left or Guitar right" in events[-2]["text"]
    assert provider.turns == []
    chosen = studio["tracks"]["Bass"]["id"]
    send(client, studio["id"], chat, "Turn the guitar down", selected_track_ids=[chosen])
    assert f'"selected_track_ids":[{chosen}]' in (provider.turns[0].context or "")


# Submitting, streaming, stopping


def test_same_message_id_starts_one_run(
    client: TestClient, provider: ChatProvider, studio: dict[str, Any], chat: str
) -> None:
    provider.scripts = [vocal_cut(studio)]
    body = {"client_id": "message-0001"}
    first = start(client, studio["id"], chat, "Turn the vocals down", **body)
    again = start(client, studio["id"], chat, "Turn the vocals down", **body)
    assert again["duplicate"] is True
    assert again["run"]["id"] == first["run"]["id"]
    follow(client, first["run"])
    late = start(client, studio["id"], chat, "Turn the vocals down", **body)
    assert late["duplicate"] is True
    assert len(provider.turns) == 1
    assert len(read(client, studio["id"], chat)["messages"]) == 2


def test_reconnect_continues_and_replays_from_the_database(
    client: TestClient, provider: ChatProvider, studio: dict[str, Any], chat: str
) -> None:
    provider.scripts = [vocal_cut(studio)]
    run = start(client, studio["id"], chat, "Turn the vocals down")["run"]
    events = follow(client, run)
    middle = events[len(events) // 2]["seq"]
    assert follow(client, run, after=middle) == [e for e in events if e["seq"] > middle]
    assert follow(client, run, after=events[-1]["seq"]) == []

    # After a restart the live log is gone; the stored events still tell the story.
    old = set_runtime(ConversationRuntime(session_factory=TestingSession))
    try:
        stored = follow(client, run)
    finally:
        set_runtime(old)
    transient = {"message.delta", "render.progress"}
    assert stored == [e for e in events if e["type"] not in transient]


def test_run_goes_on_without_a_browser_and_can_be_cancelled(
    client: TestClient, provider: ChatProvider, studio: dict[str, Any], chat: str
) -> None:
    vocals = studio["tracks"]["Vocals"]["id"]
    waiting = threading.Event()

    def hang(cancel: CancelToken) -> None:
        waiting.set()
        cancel.wait(20)

    provider.scripts = [[("set_track_gain", {"track_id": vocals, "gain_db": -1}), hang, "late"]]
    run = start(client, studio["id"], chat, "Turn the vocals down")["run"]
    assert waiting.wait(10)
    assert client.get(run_url(run)).json()["active"] is True
    other = client.post(conversations_url(studio["id"]), json={"provider": "ollama"}).json()["id"]
    busy = client.post(
        f"{conversations_url(studio['id'])}/{other}/messages", json={"content": "hi"}
    )
    assert busy.status_code == 409
    assert client.post(f"{run_url(run)}/cancel").json() == {"cancelled": True}
    assert follow(client, run)[-1]["type"] == "run.cancelled"
    info = client.get(run_url(run)).json()
    # What it had already changed is kept, listed, and can be undone.
    assert info["state"] == "cancelled" and info["can_undo"] is True
    assert client.post(f"{run_url(run)}/reject").json()["decision"] == "rejected"


def test_continue_knows_what_a_stopped_run_already_did(
    client: TestClient, provider: ChatProvider, studio: dict[str, Any], chat: str
) -> None:
    change = vocal_cut(studio)[1]
    provider.scripts = [[change, lambda cancel: cancel.cancel()], ["Nothing left to do."]]
    events = send(client, studio["id"], chat, "Turn the vocals down a little")
    assert events[-1]["type"] == "run.cancelled"
    send(client, studio["id"], chat, "Continue")
    history = "\n".join(message.content for message in provider.turns[-1].history)
    assert "Stopped before finishing. Changes already applied" in history


def test_time_limit(
    client: TestClient, provider: ChatProvider, studio: dict[str, Any], chat: str
) -> None:
    provider.scripts = [[lambda cancel: cancel.cancel("timeout")]]
    events = send(client, studio["id"], chat, "hello")
    assert events[-1]["type"] == "run.failed"
    assert events[-1]["error"]["code"] == "timeout"


def test_retries_only_before_anything_happened(
    client: TestClient, provider: ChatProvider, studio: dict[str, Any], chat: str
) -> None:
    down = AgentError("unavailable", "Ollama is not running", retryable=True)
    provider.scripts = [[down], [down], ["Here I am."]]
    events = send(client, studio["id"], chat, "hello")
    assert events[-1]["type"] == "run.completed"
    assert len(provider.turns) == 3

    provider.turns.clear()
    provider.scripts = [[*vocal_cut(studio)[:2], down], ["must not run"]]
    events = send(client, studio["id"], chat, "Turn the vocals down")
    assert events[-1]["error"]["code"] == "unavailable"
    assert len(provider.turns) == 1  # a retry could have repeated the change


def test_overflow_and_memory_errors_shrink_the_request(
    client: TestClient, provider: ChatProvider, studio: dict[str, Any], chat: str
) -> None:
    provider.scripts = [
        [AgentError("out_of_memory", "does not fit", retryable=True)],
        [AgentError("context_overflow", "too long")],
        ["Fine now."],
    ]
    events = send(client, studio["id"], chat, "hello")
    assert events[-1]["type"] == "run.completed"
    assert [t.num_ctx for t in provider.turns] == [8192, 4096, 4096]


# Conversations


def test_rename_isolation_and_tool_history(
    client: TestClient, provider: ChatProvider, studio: dict[str, Any], chat: str
) -> None:
    provider.scripts = [[("get_session", {}), "Three tracks."]]
    run = start(client, studio["id"], chat, "What is in this session?")["run"]
    follow(client, run)
    url = f"{conversations_url(studio['id'])}/{chat}"
    assert client.patch(url, json={"title": "Vocal ideas"}).json()["title"] == "Vocal ideas"
    assert client.patch(url, json={"title": "  "}).status_code == 422
    assert [c["name"] for c in client.get(f"{url}/tools").json()] == ["get_session"]

    other = client.post("/api/projects", json={"name": "Other"}).json()["id"]
    elsewhere = f"{conversations_url(other)}/{chat}"
    assert client.get(elsewhere).status_code == 404
    assert client.get(f"{elsewhere}/runs/{run['id']}/events").status_code == 404
    assert client.post(f"{elsewhere}/runs/{run['id']}/reject").status_code == 404
    assert client.post(f"{elsewhere}/messages", json={"content": "hi"}).status_code == 404


def test_interrupted_run_is_closed_at_startup(
    client: TestClient, provider: ChatProvider, studio: dict[str, Any], chat: str
) -> None:
    run = start(client, studio["id"], chat, "hello")["run"]
    follow(client, run)
    with TestingSession() as db:
        row = db.get_one(AgentRun, run["id"])
        row.state, row.finished_at = "planning", None
        db.commit()
    fresh = ConversationRuntime(session_factory=TestingSession)
    assert fresh.recover() == 1
    assert client.get(run_url(run)).json()["error"]["retryable"] is True
    old = set_runtime(fresh)
    try:
        assert follow(client, run)[-1]["type"] == "run.failed"
    finally:
        set_runtime(old)


def test_conversation_files_are_imported_once(
    client: TestClient, provider: ChatProvider, studio: dict[str, Any]
) -> None:
    folder = settings.projects_dir / studio["id"] / "session" / "assistant"
    folder.mkdir(parents=True, exist_ok=True)
    legacy = "ab" * 16
    when = "2026-12-01T10:00:00Z"
    message = {"content": "Is it loud?", "created_at": when, "status": "completed"}
    (folder / f"{legacy}.json").write_text(
        json.dumps(
            {
                "id": legacy,
                "project_id": studio["id"],
                "provider": "ollama",
                "model": "llama3.1:8b",
                "title": "Old chat",
                "created_at": when,
                "updated_at": when,
                "messages": [
                    {"id": "1" * 32, "role": "user", **message},
                    {"id": "2" * 32, "role": "assistant", **message},
                ],
            }
        )
    )
    (folder / f"{'cd' * 16}.json").write_text("{broken")
    for _ in range(2):
        listed = client.get(conversations_url(studio["id"])).json()
        assert [c["title"] for c in listed] == ["Old chat"]
    assert len(read(client, studio["id"], legacy)["messages"]) == 2
    assert (folder / "imported" / f"{legacy}.json").exists()
    assert (folder / f"{'cd' * 16}.json").exists()


def test_preferences_need_confirmation(
    client: TestClient, provider: ChatProvider, studio: dict[str, Any], chat: str
) -> None:
    events = send(client, studio["id"], chat, "I always prefer dry vocals.")
    proposal = next(e for e in events if e["type"] == "preference.proposed")
    send(client, studio["id"], chat, "hello")
    assert "prefer dry vocals" not in (provider.turns[-1].context or "")

    url = f"/api/projects/{studio['id']}/assistant/preferences"
    assert client.post(f"{url}/{proposal['id']}/confirm", json={}).status_code == 200
    send(client, studio["id"], chat, "hello again")
    assert "prefer dry vocals" in (provider.turns[-1].context or "")
    assert client.delete(f"{url}/{proposal['id']}").status_code == 204
    assert client.get(url).json() == []


def test_deleting_a_project_stops_its_run(
    client: TestClient, provider: ChatProvider, studio: dict[str, Any], chat: str
) -> None:
    waiting = threading.Event()

    def hang(cancel: CancelToken) -> None:
        waiting.set()
        cancel.wait(20)

    provider.scripts = [[hang]]
    start(client, studio["id"], chat, "hello")
    assert waiting.wait(10)
    began = time.monotonic()
    assert client.delete(f"/api/projects/{studio['id']}").status_code == 204
    assert time.monotonic() - began < 6
    assert client.get(f"/api/projects/{studio['id']}").status_code == 404


def test_skills_are_listed(client: TestClient) -> None:
    body = client.get("/api/assistant/skills").json()
    assert {s["name"] for s in body} >= {"mixing-engineer", "mastering-engineer"}
