"""Feedback on replies and versions, and the Personal Sound Profile."""

from typing import Any

from fastapi.testclient import TestClient

from app.models import AgentConversation, AgentMessage, Project
from app.services import conversations, jobs, preferences
from tests.agent_helpers import plan_answer, run
from tests.conftest import TestingSession


def new_project(client: TestClient, name: str, **settings: Any) -> dict[str, Any]:
    body: dict[str, Any] = client.post(
        "/api/projects", json={"name": name, "settings": settings}
    ).json()
    return body


def add_reply(project_id: str, reply_id: str = "reply-1") -> str:
    """A finished reply, without running a model."""
    conversation_id = project_id.replace("-", "")[:32]
    with TestingSession() as db:
        conversation = db.get(AgentConversation, conversation_id)
        if conversation is None:
            conversation = AgentConversation(
                id=conversation_id, project_id=project_id, provider="ollama", title="Mix"
            )
            db.add(conversation)
            db.flush()
        if db.get(AgentMessage, reply_id) is None:
            db.add(
                AgentMessage(
                    id=reply_id,
                    conversation_id=conversation.id,
                    position=conversations.next_position(db, conversation.id),
                    role="assistant",
                    content="hello",
                )
            )
        db.commit()
        return conversation.id


def rate(client: TestClient, project_id: str, reply: str, *wishes: str, **extra: Any) -> None:
    conversation = add_reply(project_id, reply)
    response = client.put(
        f"/api/projects/{project_id}/feedback/message/{reply}",
        json={
            "rating": "dislike",
            "wishes": list(wishes),
            "conversation_id": conversation,
            **extra,
        },
    )
    assert response.status_code == 200, response.text


def test_message_feedback_can_be_saved_edited_and_deleted(client: TestClient) -> None:
    project = new_project(client, "Song")
    conversation = add_reply(project["id"])
    url = f"/api/projects/{project['id']}/feedback/message/reply-1"
    body = {"rating": "like", "conversation_id": conversation}
    first = client.put(url, json=body).json()
    second = client.put(url, json={**body, "rating": "dislike", "comment": " Too long "}).json()
    assert second["id"] == first["id"]
    assert (second["rating"], second["comment"]) == ("dislike", "Too long")
    assert len(client.get(f"/api/projects/{project['id']}/feedback").json()) == 1
    assert client.delete(url).status_code == 204
    assert client.delete(url).status_code == 404


def test_feedback_only_attaches_to_things_in_the_project(
    client: TestClient, studio: dict[str, Any]
) -> None:
    other = new_project(client, "Other")
    conversation = add_reply(studio["id"])
    message = {"rating": "like", "conversation_id": conversation}
    assert (
        client.put(f"/api/projects/{other['id']}/feedback/message/reply-1", json=message)
    ).status_code == 404
    # The user's own message is not something to rate.
    assert (
        client.put(f"/api/projects/{studio['id']}/feedback/message/q-1", json=message)
    ).status_code == 404

    url = f"/api/projects/{studio['id']}/sessions/{studio['session_id']}"
    render = client.post(f"{url}/renders", json={"kind": "preview"}).json()
    jobs.wait(render["id"], timeout=60)
    revision = client.get(f"{url}/revisions").json()["items"][0]
    for kind, target in (("render", render["id"]), ("revision", revision["id"])):
        path = f"feedback/{kind}/{target}"
        assert (
            client.put(f"/api/projects/{other['id']}/{path}", json={"rating": "like"})
        ).status_code == 404
        saved = client.put(f"/api/projects/{studio['id']}/{path}", json={"rating": "like"})
        assert saved.json()["revision_id"] == revision["id"]


def test_technical_feedback_carries_no_wishes(client: TestClient) -> None:
    project = new_project(client, "Song")
    conversation = add_reply(project["id"])
    url = f"/api/projects/{project['id']}/feedback/message/reply-1"
    body = {"rating": "dislike", "kind": "technical", "conversation_id": conversation}
    assert client.put(url, json=body).status_code == 200
    assert client.put(url, json={**body, "wishes": ["bass:more"]}).status_code == 422
    creative = {**body, "kind": "creative"}
    assert client.put(url, json={**creative, "wishes": ["cowbell:more"]}).status_code == 422
    assert client.put(url, json={**creative, "wishes": ["bass:more", "bass:less"]}).status_code


def test_dislikes_alone_suggest_nothing(client: TestClient) -> None:
    project = new_project(client, "Song")
    for index in range(5):
        rate(client, project["id"], f"r{index}")
    rate(client, project["id"], "r9", "reverb:less")
    assert client.get("/api/preferences").json() == {"preferences": [], "suggestions": []}


def test_a_repeated_wish_is_suggested_and_saved_only_when_confirmed(client: TestClient) -> None:
    project = new_project(client, "Song")
    rate(client, project["id"], "r1", "reverb:less")
    rate(client, project["id"], "r2", "reverb:less", "bass:more")
    profile = client.get("/api/preferences").json()
    assert profile["preferences"] == []
    (suggestion,) = profile["suggestions"]
    assert (suggestion["scope"], suggestion["dimension"], suggestion["amount"]) == (
        "project",
        "reverb",
        -1,
    )

    decision = {"scope": "project", "project_id": project["id"], "dimension": "reverb"}
    after = client.post("/api/preferences/suggestions", json={**decision, "confirm": True}).json()
    assert after["suggestions"] == []
    assert after["preferences"][0]["source"] == "feedback"
    gone = client.post("/api/preferences/suggestions", json={**decision, "confirm": True})
    assert gone.status_code == 404


def test_contradicting_or_dismissed_wishes_are_left_alone(client: TestClient) -> None:
    project = new_project(client, "Song")
    rate(client, project["id"], "r1", "bass:more", "reverb:less")
    rate(client, project["id"], "r2", "bass:more", "reverb:less")
    rate(client, project["id"], "r3", "bass:less")
    (suggestion,) = client.get("/api/preferences").json()["suggestions"]
    assert suggestion["dimension"] == "reverb"
    decision = {"scope": "project", "project_id": project["id"], "dimension": "reverb"}
    client.post("/api/preferences/suggestions", json={**decision, "confirm": False})
    assert client.get("/api/preferences").json() == {"preferences": [], "suggestions": []}
    # One more is not enough to ask again; two more are.
    rate(client, project["id"], "r4", "reverb:less")
    assert client.get("/api/preferences").json()["suggestions"] == []
    rate(client, project["id"], "r5", "reverb:less")
    assert len(client.get("/api/preferences").json()["suggestions"]) == 1


def test_wishes_from_several_projects_suggest_a_general_preference(client: TestClient) -> None:
    for name in ("One", "Two"):
        project = new_project(client, name)
        rate(client, project["id"], f"{name}-1", "stereo_width:more")
    (suggestion,) = client.get("/api/preferences").json()["suggestions"]
    assert (suggestion["scope"], suggestion["project_id"]) == ("global", None)


def test_profile_can_be_edited_deleted_and_reset(client: TestClient) -> None:
    body = {"dimension": "bass", "amount": 1, "note": "Car test"}
    client.put("/api/preferences", json=body)
    (row,) = client.put("/api/preferences", json={**body, "amount": -2}).json()["preferences"]
    assert (row["amount"], row["note"]) == (-2, "Car test")
    assert client.put("/api/preferences", json={**body, "amount": 3}).status_code == 422
    assert client.put("/api/preferences", json={**body, "scope": "genre"}).status_code == 422
    assert (
        client.put("/api/preferences", json={**body, "scope": "project", "project_id": "nope"})
    ).status_code == 404
    client.put("/api/preferences", json={"dimension": "reverb", "amount": 1})
    assert len(client.delete(f"/api/preferences/{row['id']}").json()["preferences"]) == 1
    assert client.delete("/api/preferences").json()["preferences"] == []


def test_the_closest_scope_wins_and_other_projects_stay_out(client: TestClient) -> None:
    mine = new_project(client, "Mine", genre="Lo-Fi ")
    other = new_project(client, "Other")
    for body in (
        {"dimension": "reverb", "amount": 1, "note": "secret note"},
        {"dimension": "bass", "amount": 1},
        {"dimension": "dynamics", "amount": 0},
        {"dimension": "reverb", "amount": 2, "scope": "genre", "genre": "lo-fi"},
        {"dimension": "bass", "amount": -1, "scope": "project", "project_id": mine["id"]},
        {"dimension": "compression", "amount": 2, "scope": "project", "project_id": other["id"]},
    ):
        assert client.put("/api/preferences", json=body).status_code == 200
    with TestingSession() as db:
        lines = {
            p.name: preferences.prompt_lines(db, p)
            for p in (db.get(Project, mine["id"]), db.get(Project, other["id"]))
            if p is not None
        }
    assert lines["Mine"] == ["less bass (this project)", "much more reverb (genre)"]
    assert lines["Other"] == [
        "more bass (general)",
        "much more compression (this project)",
        "more reverb (general)",
    ]
    client.delete(f"/api/projects/{other['id']}")
    assert len(client.get("/api/preferences").json()["preferences"]) == 5


def test_the_planner_sees_preferences_as_defaults(
    client: TestClient, studio: dict[str, Any], fakes: Any, orchestrator: Any
) -> None:
    client.put("/api/preferences", json={"dimension": "bass", "amount": 1, "note": "private"})
    vocals = studio["tracks"]["Vocals"]["id"]
    fakes["local"].answers.append(
        plan_answer([{"tool": "set_track_gain", "arguments": {"track_id": vocals, "gain_db": 1.0}}])
    )
    run(client, studio["id"], "Balance the vocals against the bass in this mix")
    prompt = fakes["local"].requests[0].prompt
    assert '"apply_unless_request_differs":["more bass (general)"]' in prompt
    assert "private" not in prompt
