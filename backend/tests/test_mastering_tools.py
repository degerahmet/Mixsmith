"""The mastering tools, called the way an assistant calls them: alone and in a toolbox."""

import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.agents.base import CancelToken
from app.agents.policies import changes_session, needs_approval, tool_risk
from app.agents.skills import SkillRegistry
from app.agents.toolbox import Toolbox, compact_tool
from app.services import masters
from app.tools import ProjectScope, ToolContext
from app.tools.studio import REGISTRY
from tests.audio_signals import write_file
from tests.conftest import TestingSession
from tests.test_mastering_engine import music

Json = dict[str, Any]

SPEC_TOOLS = {
    "analyze_premaster",
    "analyze_master_reference",
    "compare_master_reference",
    "list_mastering_profiles",
    "create_mastering_session",
    "get_mastering_session",
    "generate_mastering_chain",
    "get_mastering_chain",
    "update_mastering_effect",
    "bypass_mastering_effect",
    "remove_mastering_effect",
    "reorder_mastering_effects",
    "set_mastering_targets",
    "render_master_preview",
    "evaluate_master",
    "compare_master_versions",
    "finalize_master",
    "export_master",
}


@pytest.fixture(autouse=True)
def idle() -> Iterator[None]:
    yield
    masters.wait_idle()


@pytest.fixture
def project(client: TestClient, tmp_path: Path) -> Json:
    body: Json = client.post("/api/projects", json={"name": "Night Song"}).json()
    body["session_id"] = body["sessions"][0]["id"]
    path = write_file(tmp_path / "mix.wav", music(6.0))
    url = f"/api/projects/{body['id']}/sessions/{body['session_id']}/tracks"
    response = client.post(url, files=[("files", ("Mix.wav", path.read_bytes()))])
    assert response.status_code == 201, response.text
    body["track_id"] = response.json()["tracks"][0]["id"]
    write_file(Path(body["workspace_path"]) / "references" / "Ref.wav", music(6.0, level=0.5))
    return body


def toolbox(project: Json, **options: Any) -> Toolbox:
    return Toolbox(
        REGISTRY,
        TestingSession,
        project_id=project["id"],
        session_id=project["session_id"],
        **options,
    )


def ok(box: Toolbox, name: str, **arguments: Any) -> Json:
    response = box.call(name, arguments)
    assert response["ok"], response
    result: Json = response["result"]
    return result


def test_every_mastering_tool_is_registered_with_its_category() -> None:
    assert set(REGISTRY.names()) >= SPEC_TOOLS
    assert all(REGISTRY.get(name).category == "mastering" for name in SPEC_TOOLS)
    for name in SPEC_TOOLS:
        assert not changes_session(name, read_only=REGISTRY.get(name).read_only), name


def test_finalize_and_export_wait_for_the_user() -> None:
    for name in ("finalize_master", "export_master"):
        risk = tool_risk(name, read_only=False, destructive=False)
        assert needs_approval("automatic_preview", risk, export_requested=False)


def test_skill_tools_exist() -> None:
    for skill in SkillRegistry().all():
        assert set(skill.tools) <= set(REGISTRY.names()), skill.name


def test_an_assistant_masters_the_open_mix(project: Json) -> None:
    box = toolbox(project)
    # No source given: the mix that is open in the studio.
    job = ok(box, "create_mastering_session")
    assert job["finished"] and job["status"] == "ready"
    key = job["session"]["mastering_id"]
    assert job["session"]["source"]["integrated_lufs"] is not None

    chain = ok(box, "generate_mastering_chain", mastering_id=key, controls={"warmth": 0.5})
    limiter = chain["chain"][-1]
    assert limiter["type"] == "limiter"
    chain = ok(box, "set_mastering_targets", mastering_id=key, integrated_lufs=-16.0)
    assert chain["targets"]["integrated_lufs"] == -16.0
    first = chain["chain"][0]
    chain = ok(box, "bypass_mastering_effect", mastering_id=key, effect_id=first["id"])
    assert chain["chain"][0]["enabled"] is False

    done = ok(box, "render_master_preview", mastering_id=key)
    assert done["finished"] and done["status"] == "done"
    result = done["evaluation"]
    assert abs(result["after"]["integrated_lufs"] + 16.0) <= 0.5
    assert "Nobody has listened" in result["note"]
    candidate = done["candidate"]["id"]
    assert ok(box, "evaluate_master", candidate_id=candidate)["findings"]
    change = ok(box, "compare_master_versions", candidate_id=candidate)
    assert change["a"] == "source" and change["loudness_change_lu"] is not None
    against = ok(
        box,
        "compare_master_reference",
        mastering_id=key,
        candidate_id=candidate,
        file_name="Ref.wav",
    )
    assert against["tonal_differences"]

    exported = ok(box, "export_master", candidate_id=candidate, format="flac")
    path = Path(project["workspace_path"]) / exported["export"]["file"]
    assert exported["status"] == "done" and path.is_file()


def test_results_stay_small_enough_for_a_local_model(project: Json) -> None:
    box = toolbox(project)
    job = ok(box, "create_mastering_session")
    done = ok(box, "render_master_preview", mastering_id=job["job_id"])
    assert len(str(done)) < 9000
    assert "timeline" not in str(done) and "history_db" not in str(done)
    for name in SPEC_TOOLS:
        assert "project_id" not in str(compact_tool(REGISTRY.get(name))["function"]["parameters"])


def test_unsafe_values_and_stale_settings_are_refused(project: Json) -> None:
    box = toolbox(project)
    key = ok(box, "create_mastering_session")["job_id"]
    loud = box.call("set_mastering_targets", {"mastering_id": key, "integrated_lufs": -5.5})
    assert loud["error"]["code"] == "unsafe_value"
    limiter = ok(box, "get_mastering_chain", mastering_id=key)["chain"][-1]["id"]
    pushed = box.call(
        "update_mastering_effect",
        {"mastering_id": key, "effect_id": limiter, "changes": {"input_gain_db": 20}},
    )
    assert pushed["error"]["code"] == "unsafe_value"
    ok(box, "set_mastering_targets", mastering_id=key, integrated_lufs=-15.0, settings_revision=1)
    stale = box.call(
        "set_mastering_targets",
        {"mastering_id": key, "integrated_lufs": -13.0, "settings_revision": 1},
    )
    assert stale["error"]["code"] == "conflict"


def test_reads_are_allowed_again_after_a_change(project: Json) -> None:
    box = toolbox(project)
    key = ok(box, "create_mastering_session")["job_id"]
    for target in (-15.0, -16.0, -17.0, -18.0):
        ok(box, "set_mastering_targets", mastering_id=key, integrated_lufs=target)
        chain = ok(box, "get_mastering_chain", mastering_id=key)
        assert chain["targets"]["integrated_lufs"] == target


def test_other_projects_are_out_of_reach(client: TestClient, project: Json) -> None:
    key = ok(toolbox(project), "create_mastering_session")["job_id"]
    other = client.post("/api/projects", json={"name": "Other"}).json()["id"]
    context = ToolContext(session_factory=TestingSession, scope=ProjectScope.only(other))
    outside = REGISTRY.call(
        "get_mastering_session", {"project_id": project["id"], "mastering_id": key}, context
    )
    assert outside["error"]["code"] == "forbidden"
    mixed = REGISTRY.call(
        "get_mastering_session", {"project_id": other, "mastering_id": key}, context
    )
    assert mixed["error"]["code"] == "not_found"


def test_stopping_the_request_stops_the_render(
    project: Json, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = CancelToken()
    box = toolbox(project, cancel=token)
    key = ok(box, "create_mastering_session")["job_id"]
    real = masters.mastering.render_master
    started = threading.Event()
    release = threading.Event()

    def slow(*args: Any, **kwargs: Any) -> Any:
        started.set()
        assert release.wait(10)
        return real(*args, **kwargs)

    monkeypatch.setattr(masters.mastering, "render_master", slow)
    answers: list[Json] = []
    caller = threading.Thread(
        target=lambda: answers.append(box.call("render_master_preview", {"mastering_id": key}))
    )
    caller.start()
    assert started.wait(10)
    token.cancel()
    caller.join(10)
    release.set()
    masters.wait_idle()
    assert answers[0]["error"]["code"] == "cancelled"
    info = ok(toolbox(project), "get_mastering_session", mastering_id=key)
    assert info["candidates"][0]["status"] == "cancelled"
