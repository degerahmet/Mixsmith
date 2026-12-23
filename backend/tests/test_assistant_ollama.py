"""Ollama provider: discovery, the bounded tool loop over the real studio tool registry,
argument validation, models without tool support, streaming, cancellation, and context
limits, against a scripted fake Ollama HTTP server on 127.0.0.1.

Set MIXSMITH_LIVE_OLLAMA=<installed model> to also run one turn against the real Ollama.
"""

import json
import os
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.agents.runtime import get_runtime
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

Reply = dict[str, Any] | list[dict[str, Any]] | tuple[int, dict[str, Any]]


class FakeOllama:
    """Answers /api/version, /api/tags, /api/show, and /api/chat from a script.

    Each /api/chat request pops the next reply: a dict (one final message), a list of
    stream chunks, or (status, body) for an HTTP error. Requests are recorded.
    """

    def __init__(self) -> None:
        self.version = "0.12.3"
        self.models: dict[str, dict[str, Any]] = {
            "llama3.1:8b": {
                "capabilities": ["completion", "tools"],
                "context": 131072,
                "family": "llama",
                "size": "8.0B",
            },
            "llama2:7b": {
                "capabilities": ["completion"],
                "context": 4096,
                "family": "llama",
                "size": "7B",
            },
            "qwen2.5:7b": {
                "capabilities": ["completion", "tools"],
                "context": 32768,
                "family": "qwen2",
                "size": "7.6B",
            },
        }
        self.replies: list[Reply] = []
        self.requests: list[dict[str, Any]] = []
        self.chunk_delay = 0.0
        self.report_usage = True
        self.closed = threading.Event()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

            def send_json(self, status: int, body: Any) -> None:
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:
                if self.path == "/api/version":
                    self.send_json(200, {"version": fake.version})
                elif self.path == "/api/tags":
                    self.send_json(
                        200,
                        {
                            "models": [
                                {
                                    "name": name,
                                    "model": name,
                                    "size": 4_000_000_000,
                                    "digest": name,
                                    "details": {"family": m["family"], "parameter_size": m["size"]},
                                }
                                for name, m in fake.models.items()
                            ]
                        },
                    )
                else:
                    self.send_json(404, {"error": "not found"})

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/api/show":
                    model = fake.models.get(body["model"])
                    if model is None:
                        self.send_json(404, {"error": f"model '{body['model']}' not found"})
                        return
                    self.send_json(
                        200,
                        {
                            "capabilities": model["capabilities"],
                            "model_info": {f"{model['family']}.context_length": model["context"]},
                            "details": {"family": model["family"]},
                        },
                    )
                    return
                if self.path != "/api/chat":
                    self.send_json(404, {"error": "not found"})
                    return
                fake.requests.append(body)
                reply = fake.replies.pop(0) if fake.replies else {"content": "(no script)"}
                if isinstance(reply, tuple):
                    self.send_json(*reply)
                    return
                chunks = reply if isinstance(reply, list) else [reply]
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.end_headers()
                try:
                    for i, chunk in enumerate(chunks):
                        last = i == len(chunks) - 1
                        line = {
                            "model": body["model"],
                            "message": {"role": "assistant", **chunk},
                            "done": last,
                        }
                        if last and fake.report_usage:
                            line.update(prompt_eval_count=100, eval_count=20)
                        self.wfile.write((json.dumps(line) + "\n").encode())
                        self.wfile.flush()
                        if fake.chunk_delay:
                            time.sleep(fake.chunk_delay)
                except (BrokenPipeError, ConnectionResetError):
                    fake.closed.set()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def ollama(client: TestClient) -> Iterator[FakeOllama]:
    fake = FakeOllama()
    response = client.patch("/api/assistant/config", json={"ollama": {"base_url": fake.url}})
    assert response.status_code == 200, response.text
    yield fake
    fake.stop()


def setup(client: TestClient, model: str = "llama3.1:8b") -> tuple[dict[str, Any], str]:
    project = create_project(client, ai_provider="ollama", ollama_model=model)
    response = client.post(conversations_url(project["id"]), json={})
    assert response.status_code == 201, response.text
    assert response.json()["model"] == model
    return project, response.json()["id"]


def tool_call(name: str, arguments: Any) -> dict[str, Any]:
    return {"content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]}


def tool_messages(request: dict[str, Any]) -> list[dict[str, Any]]:
    return [m for m in request["messages"] if m["role"] == "tool"]


# Discovery and configuration


def test_availability_and_local_label(client: TestClient, ollama: FakeOllama) -> None:
    overview = client.get("/api/assistant").json()
    status = next(p for p in overview["providers"] if p["info"]["id"] == "ollama")
    assert status["info"]["inference"] == "local"
    assert "stays on this machine" in status["info"]["data_notice"]
    assert status["availability"]["available"] is True
    assert status["availability"]["version"] == "0.12.3"
    assert status["availability"]["capabilities"]["tool_calling"] is True


def test_not_running(client: TestClient) -> None:
    client.patch("/api/assistant/config", json={"ollama": {"base_url": "http://127.0.0.1:9"}})
    overview = client.get("/api/assistant").json()
    status = next(p for p in overview["providers"] if p["info"]["id"] == "ollama")
    assert status["availability"]["available"] is False
    assert status["availability"]["error_code"] == "unavailable"
    assert "ollama serve" in status["availability"]["message"]
    project, conversation_id = setup(client)
    response = client.post(
        f"{conversations_url(project['id'])}/{conversation_id}/messages", json={"content": "hi"}
    )
    assert response.status_code == 503
    assert response.json()["code"] == "unavailable"
    models = client.get("/api/assistant/providers/ollama/models")
    assert models.status_code == 503


def test_lists_installed_models_llama_first(client: TestClient, ollama: FakeOllama) -> None:
    body = client.get("/api/assistant/providers/ollama/models").json()
    assert [m["name"] for m in body["models"]] == ["llama2:7b", "llama3.1:8b", "qwen2.5:7b"]
    llama3 = body["models"][1]
    assert llama3["is_llama"] is True
    assert llama3["supports_tools"] is True
    assert llama3["context_length"] == 131072
    assert body["models"][0]["supports_tools"] is False
    assert body["models"][2]["is_llama"] is False


def test_config_is_validated_and_saved(client: TestClient) -> None:
    remote = client.patch(
        "/api/assistant/config", json={"ollama": {"base_url": "http://192.168.1.20:11434"}}
    )
    assert remote.status_code == 422
    assert "must run on this machine" in remote.json()["detail"]
    assert (
        client.patch("/api/assistant/config", json={"ollama": {"context_tokens": 100}}).status_code
        == 422
    )

    response = client.patch(
        "/api/assistant/config",
        json={
            "ollama": {"model": "llama3.1:8b", "context_tokens": 16384, "max_tool_rounds": 3},
            "codex": {"cloud_consent": True},
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["ollama"]["context_tokens"] == 16384
    assert body["codex"]["consented_at"] is not None
    on_disk = json.loads((settings.data_dir / "assistant.json").read_text())
    assert on_disk["ollama"]["max_tool_rounds"] == 3

    cleared = client.patch(
        "/api/assistant/config", json={"ollama": {"model": ""}, "codex": {"cloud_consent": False}}
    ).json()
    assert cleared["ollama"]["model"] is None
    assert cleared["ollama"]["context_tokens"] == 16384  # untouched
    assert cleared["codex"]["consented_at"] is None


def test_conversation_needs_a_provider(client: TestClient) -> None:
    project = create_project(client)
    response = client.post(conversations_url(project["id"]), json={})
    assert response.status_code == 400
    assert response.json()["code"] == "invalid_request"
    assert client.post(conversations_url("missing"), json={}).status_code == 404


# The tool loop


def test_tool_loop_with_the_real_registry(client: TestClient, ollama: FakeOllama) -> None:
    project, conversation_id = setup(client)
    session_id = project["sessions"][0]["id"]
    ollama.replies = [
        tool_call("get_session", {"project_id": project["id"], "session_id": session_id}),
        [{"content": "The session "}, {"content": "has no tracks yet."}],
    ]
    events = send(client, project["id"], conversation_id, "What is in my session?")
    assert types(events) == [
        "tool.started",
        "tool.completed",
        "message.delta",
        "message.delta",
        "message.completed",
        "run.completed",
    ]
    by_type = {event["type"]: event for event in events}
    assert by_type["tool.started"]["arguments"]["session_id"] == session_id
    assert by_type["tool.completed"]["summary"] == "done (revision 1)"
    assert by_type["message.completed"]["text"] == "The session has no tracks yet."
    assert by_type["run.completed"]["usage"] == {"input_tokens": 200, "output_tokens": 40}
    # The count grows while the reply is still being made.
    counts = [
        (e["input_tokens"], e["output_tokens"]) for e in events if e["type"] == "usage.updated"
    ]
    assert counts == [(100, 20), (200, 40)]
    url = f"{conversations_url(project['id'])}/{conversation_id}"
    question, answer = client.get(url).json()["messages"]
    assert (answer["input_tokens"], answer["output_tokens"]) == (200, 40)
    assert question["input_tokens"] is None
    assert by_type["run.started"]["inference"] == "local"

    first, second = ollama.requests
    names = {t["function"]["name"] for t in first["tools"]}
    assert "get_session" in names
    assert not names & {"set_track_gain", "apply_eq", "export_audio"}  # it was a question
    assert first["options"]["num_ctx"] == 8192  # the configured limit, below the model's
    assert first["messages"][0]["role"] == "system"
    assert project["id"] in first["messages"][0]["content"]
    result = json.loads(tool_messages(second)[0]["content"])
    assert result["ok"] is True
    assert result["result"]["name"] == "Main mix"
    assert tool_messages(second)[0]["tool_name"] == "get_session"

    stored = read(client, project["id"], conversation_id)
    assert stored["messages"][1]["content"] == "The session has no tracks yet."

    # The next turn replays the conversation as history.
    ollama.replies = [{"content": "Still nothing."}]
    send(client, project["id"], conversation_id, "Anything else?")
    roles = [m["role"] for m in ollama.requests[-1]["messages"]]
    assert roles == ["system", "user", "assistant", "user"]


def test_missing_token_counts_stay_unknown(client: TestClient, ollama: FakeOllama) -> None:
    project, conversation_id = setup(client)
    ollama.report_usage = False
    ollama.replies = [{"content": "Hello."}]
    events = send(client, project["id"], conversation_id, "Hi")
    assert events[-1]["usage"] == {"input_tokens": None, "output_tokens": None}
    assert not [e for e in events if e["type"] == "usage.updated"]
    url = f"{conversations_url(project['id'])}/{conversation_id}"
    assert client.get(url).json()["messages"][-1]["input_tokens"] is None


def test_tools_are_scoped_to_the_project(client: TestClient, ollama: FakeOllama) -> None:
    project, conversation_id = setup(client)
    other = create_project(client)
    ollama.replies = [
        tool_call(
            "get_session", {"project_id": other["id"], "session_id": other["sessions"][0]["id"]}
        ),
        {"content": "I cannot see that project."},
    ]
    events = send(client, project["id"], conversation_id, "Look at the other song")
    finished = next(e for e in events if e["type"] == "tool.failed")
    assert finished["error_code"] in ("forbidden", "not_found")


def test_invalid_arguments_are_reported_back(client: TestClient, ollama: FakeOllama) -> None:
    project, conversation_id = setup(client)
    ollama.replies = [
        tool_call("get_session", {"project_id": project["id"], "session_id": "first"}),
        tool_call("get_session", "not json"),
        tool_call("delete_everything", {}),
        {"content": "Sorry, I could not read the session."},
    ]
    events = send(client, project["id"], conversation_id, "hi")
    finished = [e for e in events if e["type"] == "tool.failed"]
    assert [e["error_code"] for e in finished] == [
        "invalid_arguments",
        "invalid_arguments",
        "unknown_tool",
    ]
    assert "session_id" in finished[0]["summary"]
    assert events[-1]["type"] == "run.failed"  # three invalid calls in a row end the loop
    assert events[-1]["error"]["code"] == "tool_loop_limit"
    assert "no tool named 'delete_everything'" in finished[2]["summary"]
    # Each error went back to the model before its next attempt.
    fed_back = json.loads(tool_messages(ollama.requests[2])[-1]["content"])
    assert fed_back["error"]["code"] == "invalid_arguments"
    assert len(ollama.requests) == 3  # the loop stopped; the 4th reply was never needed


def test_string_arguments_are_parsed(client: TestClient, ollama: FakeOllama) -> None:
    project, conversation_id = setup(client)
    arguments = json.dumps(
        {"project_id": project["id"], "session_id": project["sessions"][0]["id"]}
    )
    ollama.replies = [tool_call("get_session", arguments), {"content": "ok"}]
    events = send(client, project["id"], conversation_id, "hi")
    assert "tool.completed" in types(events)


def test_tool_call_written_as_text_is_run(client: TestClient, ollama: FakeOllama) -> None:
    project, conversation_id = setup(client)
    text_call = json.dumps({"name": "get_session", "parameters": {}})
    ollama.replies = [
        [{"content": "```json\n"}, {"content": text_call}, {"content": "\n```"}],
        {"content": "You have one project."},
    ]
    events = send(client, project["id"], conversation_id, "hi")
    assert types(events) == [
        "tool.started",
        "tool.completed",
        "message.delta",
        "message.completed",
        "run.completed",
    ]
    assert next(e for e in events if e["type"] == "tool.started")["name"] == "get_session"
    # The JSON was held back, not shown as the answer.
    assert all("get_session" not in e.get("text", "") for e in events)


def test_plain_json_answer_is_not_a_tool_call(client: TestClient, ollama: FakeOllama) -> None:
    project, conversation_id = setup(client)
    ollama.replies = [{"content": '{"lufs": -14}'}]
    events = send(client, project["id"], conversation_id, "hi")
    assert types(events) == ["message.delta", "message.completed", "run.completed"]
    assert events[-2]["text"] == '{"lufs": -14}'


def test_loop_is_bounded(client: TestClient, ollama: FakeOllama) -> None:
    client.patch("/api/assistant/config", json={"ollama": {"max_tool_rounds": 3}})
    project, conversation_id = setup(client)
    ollama.replies = [
        tool_call("get_session", {}),
        tool_call("list_tracks", {}),
        tool_call("get_session", {}),
        {"content": "Here is what I found."},
    ]
    events = send(client, project["id"], conversation_id, "hi")
    assert len(ollama.requests) == 4
    assert "tools" not in ollama.requests[-1]  # the wrap-up call offers no tools
    assert "Stop using tools" in ollama.requests[-1]["messages"][-1]["content"]
    notice = next(e for e in events if e["type"] == "notice")
    assert "3 tool rounds" in notice["message"]
    assert events[-2]["text"] == "Here is what I found."
    assert events[-1]["type"] == "run.completed"


def test_tool_call_budget(client: TestClient, ollama: FakeOllama) -> None:
    client.patch("/api/assistant/config", json={"ollama": {"max_tool_calls": 2}})
    project, conversation_id = setup(client)
    ids = {"project_id": project["id"], "session_id": project["sessions"][0]["id"]}
    many = {
        "content": "",
        "tool_calls": [
            {"function": {"name": name, "arguments": ids}}
            for name in ("get_session", "list_tracks", "get_session", "list_tracks")
        ],
    }
    ollama.replies = [many, {"content": "Done."}]
    events = send(client, project["id"], conversation_id, "hi")
    assert types(events).count("tool.started") == 2
    assert "2 tool calls" in next(e for e in events if e["type"] == "notice")["message"]
    assert events[-1]["type"] == "run.completed"


def test_repeated_identical_calls_are_refused(client: TestClient, ollama: FakeOllama) -> None:
    project, conversation_id = setup(client)
    ollama.replies = [tool_call("get_session", {}) for _ in range(3)]
    ollama.replies.append({"content": "ok"})
    events = send(client, project["id"], conversation_id, "hi")
    assert types(events).count("tool.completed") == 2
    failed = [e for e in events if e["type"] == "tool.failed"]
    assert [e["error_code"] for e in failed] == ["repeated_call"]


# Models without tool support


def test_model_without_tools_gets_a_snapshot(client: TestClient, ollama: FakeOllama) -> None:
    project, conversation_id = setup(client, model="llama2:7b")
    ollama.replies = [{"content": "Try cutting 200 Hz on the guitar."}]
    events = send(client, project["id"], conversation_id, "Any tips?")
    assert types(events) == ["notice", "message.delta", "message.completed", "run.completed"]
    notice = next(e for e in events if e["type"] == "notice")
    assert "does not support tool calling" in notice["message"]
    request = ollama.requests[0]
    assert "tools" not in request
    system = request["messages"][0]["content"]
    assert "cannot change the session" in system
    assert "Main mix" in system  # the snapshot
    assert request["options"]["num_ctx"] == 4096  # capped to the model's context


def test_tools_refused_by_server_falls_back(client: TestClient, ollama: FakeOllama) -> None:
    ollama.models["llama3.1:8b"]["capabilities"] = None  # an older server that does not say
    project, conversation_id = setup(client)
    ollama.replies = [
        (400, {"error": "registry.ollama.ai/library/llama3.1:8b does not support tools"}),
        {"content": "Snapshot answer."},
    ]
    events = send(client, project["id"], conversation_id, "hi")
    assert types(events) == ["notice", "message.delta", "message.completed", "run.completed"]
    assert "tools" in ollama.requests[0]
    assert "tools" not in ollama.requests[1]


def test_tool_calling_can_be_switched_off(client: TestClient, ollama: FakeOllama) -> None:
    client.patch("/api/assistant/config", json={"ollama": {"tool_calling": "off"}})
    project, conversation_id = setup(client)
    ollama.replies = [{"content": "ok"}]
    events = send(client, project["id"], conversation_id, "hi")
    assert "tools" not in ollama.requests[0]
    assert "notice" not in types(events)


def test_old_server_gets_unstreamed_tool_rounds(client: TestClient, ollama: FakeOllama) -> None:
    ollama.version = "0.5.7"
    project, conversation_id = setup(client)
    ollama.replies = [{"content": "ok"}]
    send(client, project["id"], conversation_id, "hi")
    assert ollama.requests[0]["stream"] is False
    assert "tools" in ollama.requests[0]


# Errors, context, cancellation


def test_missing_model(client: TestClient, ollama: FakeOllama) -> None:
    project, conversation_id = setup(client, model="mistral:7b")
    events = send(client, project["id"], conversation_id, "hi")
    assert types(events) == ["run.failed"]
    assert events[-1]["error"]["code"] == "model_not_found"
    assert "ollama pull mistral:7b" in events[-1]["error"]["message"]


def test_no_model_chosen(client: TestClient, ollama: FakeOllama) -> None:
    project = create_project(client, ai_provider="ollama")
    conversation_id = client.post(conversations_url(project["id"]), json={}).json()["id"]
    events = send(client, project["id"], conversation_id, "hi")
    assert events[-1]["error"]["code"] == "invalid_request"


def test_history_is_trimmed_to_the_context_limit(client: TestClient, ollama: FakeOllama) -> None:
    client.patch("/api/assistant/config", json={"ollama": {"context_tokens": 2048}})
    project, conversation_id = setup(client)
    for i in range(6):
        ollama.replies = [{"content": f"answer {i} " + "x" * 1500}]
        send(client, project["id"], conversation_id, f"question {i} " + "y" * 1500)
    messages = ollama.requests[-1]["messages"]
    assert messages[-1]["content"].startswith("question 5")
    assert len(messages) < 12  # older turns were dropped
    assert ollama.requests[-1]["options"]["num_ctx"] == 2048


def test_message_too_large_for_the_context(client: TestClient, ollama: FakeOllama) -> None:
    client.patch("/api/assistant/config", json={"ollama": {"context_tokens": 2048}})
    project, conversation_id = setup(client)
    events = send(client, project["id"], conversation_id, "z" * 8000)
    assert events[-1]["error"]["code"] == "context_overflow"
    assert ollama.requests == []


def test_message_length_is_validated(client: TestClient, ollama: FakeOllama) -> None:
    project, conversation_id = setup(client)
    url = f"{conversations_url(project['id'])}/{conversation_id}/messages"
    assert client.post(url, json={"content": ""}).status_code == 422
    assert client.post(url, json={"content": "x" * 8001}).status_code == 422


def test_cancel_stops_streaming(client: TestClient, ollama: FakeOllama) -> None:
    project, conversation_id = setup(client)
    ollama.chunk_delay = 0.5
    ollama.replies = [[{"content": f"word{i} "} for i in range(40)]]
    url = f"{conversations_url(project['id'])}/{conversation_id}"
    run = start(client, project["id"], conversation_id, "hi")["run"]
    log = get_runtime().events.get(run["id"])
    assert log is not None
    deadline = time.monotonic() + 10
    while not any(e.type == "message.delta" for e in log.after(0)):
        assert time.monotonic() < deadline
        time.sleep(0.05)
    started = time.monotonic()
    assert client.post(f"{url}/cancel").json() == {"cancelled": True}
    events = follow(client, run)
    assert time.monotonic() - started < 3  # not the 20 s the full reply would take
    assert events[-1]["type"] == "run.cancelled"
    stored = client.get(url).json()["messages"][-1]
    assert stored["status"] == "cancelled"
    assert stored["content"].startswith("word0")


def test_conversations_list_and_delete(client: TestClient, ollama: FakeOllama) -> None:
    project, conversation_id = setup(client)
    ollama.replies = [{"content": "ok"}]
    send(client, project["id"], conversation_id, "First question")
    listed = client.get(conversations_url(project["id"])).json()
    assert [c["title"] for c in listed] == ["First question"]
    assert listed[0]["message_count"] == 2
    assert listed[0]["provider"] == "ollama"

    url = f"{conversations_url(project['id'])}/{conversation_id}"
    assert client.delete(url).status_code == 204
    assert client.get(url).status_code == 404
    assert client.get(f"{conversations_url(project['id'])}/../../etc").status_code == 404
    assert client.get(f"{conversations_url(project['id'])}/{'a' * 32}").status_code == 404


@pytest.mark.skipif(
    not os.environ.get("MIXSMITH_LIVE_OLLAMA"),
    reason="Set MIXSMITH_LIVE_OLLAMA=<installed model> to run against the real Ollama",
)
def test_live_ollama_turn(client: TestClient) -> None:
    """One real turn on 127.0.0.1:11434. Never downloads a model."""
    project, conversation_id = setup(client, os.environ["MIXSMITH_LIVE_OLLAMA"])
    events = send(client, project["id"], conversation_id, "List the tracks in this session.")
    assert events[-1]["type"] == "run.completed", events
    assert any(e["type"] == "message.completed" and e["text"] for e in events), events
