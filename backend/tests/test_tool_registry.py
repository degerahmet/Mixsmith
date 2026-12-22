"""The shared studio tool registry: scope, validation, revisions, safety, and every tool.

These call the registry directly, the way the Ollama provider will. test_mcp_server.py
covers the same tools over MCP.
"""

import os
import threading
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.tools import ProjectScope, ToolContext
from app.tools.studio import REGISTRY
from tests.audio_signals import noise, sine, write_file
from tests.conftest import TestingSession


@pytest.fixture
def project(client: TestClient, tmp_path: Path) -> dict[str, Any]:
    """A project with two stems and one reference file."""
    body: dict[str, Any] = client.post("/api/projects", json={"name": "Night Song"}).json()
    session_id = body["sessions"][0]["id"]
    files = [
        (
            "files",
            ("Drums.wav", write_file(tmp_path / "d.wav", noise(2.0, amplitude=0.2)).read_bytes()),
        ),
        (
            "files",
            (
                "Bass.wav",
                write_file(tmp_path / "b.wav", sine(80.0, 2.0, amplitude=0.4)).read_bytes(),
            ),
        ),
    ]
    response = client.post(f"/api/projects/{body['id']}/sessions/{session_id}/tracks", files=files)
    assert response.status_code == 201, response.text
    body["session_id"] = session_id
    body["tracks"] = response.json()["tracks"]
    write_file(
        Path(body["workspace_path"]) / "references" / "Pro Master.wav",
        sine(1000.0, 2.0, amplitude=0.8, channels=2),
    )
    return body


def ctx_for(*project_ids: str) -> ToolContext:
    scope = ProjectScope.only(*project_ids) if project_ids else ProjectScope.all_projects()
    return ToolContext(session_factory=TestingSession, scope=scope)


def ok(name: str, ctx: ToolContext, **arguments: Any) -> dict[str, Any]:
    response = REGISTRY.call(name, arguments, ctx)
    assert response["ok"], response
    result: dict[str, Any] = response["result"]
    return result


def error(name: str, ctx: ToolContext, **arguments: Any) -> dict[str, Any]:
    response = REGISTRY.call(name, arguments, ctx)
    assert not response["ok"], response
    failure: dict[str, Any] = response["error"]
    return failure


def revision(ctx: ToolContext, project: dict[str, Any]) -> int:
    session = ok("get_session", ctx, project_id=project["id"], session_id=project["session_id"])
    value: int = session["revision"]
    return value


# The registry itself

EXPECTED_TOOLS = {
    "list_projects",
    "get_session",
    "list_tracks",
    "analyze_track",
    "analyze_mix",
    "analyze_reference",
    "detect_frequency_masking",
    "set_track_gain",
    "set_track_pan",
    "set_track_mute",
    "set_track_solo",
    "apply_eq",
    "apply_compression",
    "apply_limiter",
    "apply_reverb",
    "update_effect",
    "remove_effect",
    "render_preview",
    "compare_audio_versions",
    "get_mastering_metrics",
    "export_audio",
}


def test_registry_has_every_tool_with_a_description_and_schema() -> None:
    names = set(REGISTRY.names())
    assert names >= EXPECTED_TOOLS
    for spec in REGISTRY.specs():
        assert len(spec.description) > 30, spec.name
        assert spec.input_schema()["type"] == "object"
        assert spec.output_schema()["type"] == "object"
    # Nothing that deletes projects, tracks, or files.
    assert not any("delete" in name or "import" in name for name in names)


def test_ollama_tool_definitions_are_self_contained() -> None:
    tools = REGISTRY.ollama_tools()
    assert {tool["function"]["name"] for tool in tools} == set(REGISTRY.names())
    assert all(tool["type"] == "function" for tool in tools)
    assert "$ref" not in str(tools)
    gain = next(t for t in tools if t["function"]["name"] == "set_track_gain")["function"]
    props = gain["parameters"]["properties"]
    assert props["gain_db"]["minimum"] == -96.0
    assert props["gain_db"]["maximum"] == 24.0
    assert set(gain["parameters"]["required"]) == {
        "project_id",
        "track_id",
        "expected_revision",
        "gain_db",
    }
    # Effect settings reuse the engine's own ranges.
    compressor = next(t for t in tools if t["function"]["name"] == "apply_compression")
    ratio = compressor["function"]["parameters"]["properties"]["ratio"]
    assert (ratio["minimum"], ratio["maximum"]) == (1.0, 30.0)


def test_unknown_tool_and_bad_arguments_are_structured_errors(project: dict[str, Any]) -> None:
    ctx = ctx_for(project["id"])
    assert error("rm_rf", ctx)["code"] == "unknown_tool"
    failure = error(
        "set_track_gain",
        ctx,
        project_id=project["id"],
        track_id=project["tracks"][0]["id"],
        expected_revision=1,
        gain_db=60,
    )
    assert failure["code"] == "invalid_arguments"
    assert failure["errors"][0]["field"] == "gain_db"
    # Unknown fields are refused, not ignored.
    failure = error("list_projects", ctx, path="/etc/passwd")
    assert failure["code"] == "invalid_arguments"


# Scope


def test_scope_limits_projects(client: TestClient, project: dict[str, Any]) -> None:
    other = client.post("/api/projects", json={"name": "Other"}).json()
    scoped = ok("list_projects", ctx_for(project["id"]))
    assert [p["id"] for p in scoped["projects"]] == [project["id"]]
    assert scoped["projects"][0]["sessions"][0]["track_count"] == 2
    everything = ok("list_projects", ctx_for())
    assert {p["id"] for p in everything["projects"]} == {project["id"], other["id"]}

    failure = error(
        "get_session",
        ctx_for(project["id"]),
        project_id=other["id"],
        session_id=other["sessions"][0]["id"],
    )
    assert failure["code"] == "forbidden"


def test_tracks_and_sessions_of_another_project_are_not_found(
    client: TestClient, project: dict[str, Any]
) -> None:
    other = client.post("/api/projects", json={"name": "Other"}).json()
    ctx = ctx_for(project["id"], other["id"])
    failure = error(
        "analyze_track", ctx, project_id=other["id"], track_id=project["tracks"][0]["id"]
    )
    assert failure["code"] == "not_found"
    failure = error("get_session", ctx, project_id=other["id"], session_id=project["session_id"])
    assert failure["code"] == "not_found"


@pytest.mark.parametrize(
    "file_name",
    ["../project.json", "../../mixsmith.db", "/etc/passwd", "..", ".hidden.wav", "sub/x.wav"],
)
def test_reference_names_cannot_escape_the_references_folder(
    project: dict[str, Any], file_name: str
) -> None:
    failure = error(
        "analyze_reference", ctx_for(project["id"]), project_id=project["id"], file_name=file_name
    )
    assert failure["code"] == "not_found"


def test_symlinked_reference_outside_the_workspace_is_refused(
    project: dict[str, Any], tmp_path: Path
) -> None:
    outside = write_file(tmp_path / "secret.wav", sine(440.0, 1.0))
    link = Path(project["workspace_path"]) / "references" / "link.wav"
    os.symlink(outside, link)
    failure = error(
        "analyze_reference", ctx_for(project["id"]), project_id=project["id"], file_name="link.wav"
    )
    assert failure["code"] == "not_found"
    session = ok(
        "get_session",
        ctx_for(project["id"]),
        project_id=project["id"],
        session_id=project["session_id"],
    )
    assert [r["file_name"] for r in session["references"]] == ["Pro Master.wav"]


# Reading


def test_get_session_and_list_tracks(project: dict[str, Any]) -> None:
    ctx = ctx_for(project["id"])
    session = ok("get_session", ctx, project_id=project["id"], session_id=project["session_id"])
    assert session["name"] == "Main mix"
    assert session["revision"] >= 1
    assert [t["name"] for t in session["tracks"]] == ["Drums", "Bass"]
    assert session["master"] == {"gain_db": 0.0, "effects": []}
    assert session["references"][0]["file_name"] == "Pro Master.wav"
    listed = ok("list_tracks", ctx, project_id=project["id"], session_id=project["session_id"])
    assert listed["revision"] == session["revision"]
    assert listed["tracks"] == session["tracks"]


def test_analysis_tools(project: dict[str, Any]) -> None:
    ctx = ctx_for(project["id"])
    pid, sid = project["id"], project["session_id"]
    bass = project["tracks"][1]["id"]
    track = ok("analyze_track", ctx, project_id=pid, track_id=bass)
    assert track["analysis"]["levels"]["sample_peak_dbfs"] == pytest.approx(-7.96, abs=0.1)
    mix = ok("analyze_mix", ctx, project_id=pid, session_id=sid)
    assert mix["analysis"]["duration_seconds"] == pytest.approx(2.0, abs=0.01)
    reference = ok("analyze_reference", ctx, project_id=pid, file_name="Pro Master.wav")
    assert reference["analysis"]["channels"] == 2
    # The cached reference report is reused.
    assert ok("analyze_reference", ctx, project_id=pid, file_name="Pro Master.wav") == reference
    masking = ok("detect_frequency_masking", ctx, project_id=pid, session_id=sid)
    assert "pairs" in masking["masking"]


# Changes and revisions


def test_mixer_changes_bump_the_revision(project: dict[str, Any], client: TestClient) -> None:
    ctx = ctx_for(project["id"])
    pid, drums = project["id"], project["tracks"][0]["id"]
    rev = revision(ctx, project)
    result = ok(
        "set_track_gain", ctx, project_id=pid, track_id=drums, expected_revision=rev, gain_db=-3.5
    )
    assert result["track"]["gain_db"] == -3.5
    assert result["revision"] == rev + 1
    result = ok(
        "set_track_pan", ctx, project_id=pid, track_id=drums, expected_revision=rev + 1, pan=-0.4
    )
    result = ok(
        "set_track_mute", ctx, project_id=pid, track_id=drums, expected_revision=rev + 2, mute=True
    )
    result = ok(
        "set_track_solo", ctx, project_id=pid, track_id=drums, expected_revision=rev + 3, solo=True
    )
    assert result["revision"] == rev + 4
    track = client.get(f"/api/projects/{pid}/tracks/{drums}").json()
    assert (track["gain_db"], track["pan"], track["mute"], track["solo"]) == (
        -3.5,
        -0.4,
        True,
        True,
    )
    # The workspace mirror follows the database.
    mirror = (Path(project["workspace_path"]) / "session" / "project.json").read_text()
    assert '"gain_db": -3.5' in mirror


def test_stale_revision_is_a_conflict(project: dict[str, Any], client: TestClient) -> None:
    ctx = ctx_for(project["id"])
    pid, drums = project["id"], project["tracks"][0]["id"]
    rev = revision(ctx, project)
    # Someone changes the session in the studio (REST API).
    response = client.patch(f"/api/projects/{pid}/tracks/{drums}", json={"gain_db": -6.0})
    assert response.status_code == 200
    failure = error(
        "set_track_gain", ctx, project_id=pid, track_id=drums, expected_revision=rev, gain_db=2.0
    )
    assert failure["code"] == "conflict"
    assert failure["current_revision"] == rev + 1
    # The studio's edit survives.
    assert client.get(f"/api/projects/{pid}/tracks/{drums}").json()["gain_db"] == -6.0
    sessions = client.get(f"/api/projects/{pid}/sessions").json()
    assert sessions[0]["revision"] == rev + 1


def test_concurrent_writers_from_one_revision_only_one_wins(project: dict[str, Any]) -> None:
    ctx = ctx_for(project["id"])
    pid = project["id"]
    rev = revision(ctx, project)
    results: list[dict[str, Any]] = []
    barrier = threading.Barrier(6)

    def write(index: int) -> None:
        barrier.wait()
        track = project["tracks"][index % 2]["id"]
        results.append(
            REGISTRY.call(
                "set_track_gain",
                {"project_id": pid, "track_id": track, "expected_revision": rev, "gain_db": -index},
                ctx,
            )
        )

    threads = [threading.Thread(target=write, args=(i,)) for i in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sum(r["ok"] for r in results) == 1
    assert all(r["error"]["code"] == "conflict" for r in results if not r["ok"])
    assert revision(ctx, project) == rev + 1


def test_effect_chain_tools(project: dict[str, Any], client: TestClient) -> None:
    ctx = ctx_for(project["id"])
    pid, sid, bass = project["id"], project["session_id"], project["tracks"][1]["id"]
    rev = revision(ctx, project)

    eq = ok(
        "apply_eq",
        ctx,
        project_id=pid,
        track_id=bass,
        expected_revision=rev,
        bands=[{"kind": "low_shelf", "frequency_hz": 120, "gain_db": -2.5}],
    )
    assert (eq["index"], eq["target"], eq["effect"]["type"]) == (0, "track", "eq")
    comp = ok(
        "apply_compression",
        ctx,
        project_id=pid,
        track_id=bass,
        expected_revision=eq["revision"],
        threshold_db=-24,
        ratio=4,
    )
    assert comp["index"] == 1
    assert comp["effect"]["attack_ms"] == 10.0  # engine default
    verb = ok(
        "apply_reverb",
        ctx,
        project_id=pid,
        track_id=bass,
        expected_revision=comp["revision"],
        wet_level=0.1,
        position=0,
    )
    assert [e["type"] for e in verb["chain"]] == ["reverb", "eq", "compressor"]

    limiter = ok(
        "apply_limiter",
        ctx,
        project_id=pid,
        session_id=sid,
        expected_revision=verb["revision"],
        ceiling_db=-1.0,
        input_gain_db=3.0,
    )
    assert limiter["target"] == "master"
    master = client.get(f"/api/projects/{pid}/sessions/{sid}/master").json()
    assert master["effects"][0]["type"] == "limiter"

    updated = ok(
        "update_effect",
        ctx,
        project_id=pid,
        track_id=bass,
        expected_revision=limiter["revision"],
        index=2,
        effect_type="compressor",
        changes={"threshold_db": -18, "enabled": False},
    )
    assert updated["effect"]["threshold_db"] == -18
    assert updated["effect"]["enabled"] is False
    assert updated["effect"]["ratio"] == 4

    removed = ok(
        "remove_effect",
        ctx,
        project_id=pid,
        track_id=bass,
        expected_revision=updated["revision"],
        index=0,
        effect_type="reverb",
    )
    assert removed["effect"]["type"] == "reverb"
    track = client.get(f"/api/projects/{pid}/tracks/{bass}").json()
    assert [e["type"] for e in track["effects"]] == ["eq", "compressor"]


def test_effect_edits_are_validated(project: dict[str, Any]) -> None:
    ctx = ctx_for(project["id"])
    pid, sid, bass = project["id"], project["session_id"], project["tracks"][1]["id"]
    rev = revision(ctx, project)
    # Out of range, on both the add and the update path.
    assert (
        error(
            "apply_compression",
            ctx,
            project_id=pid,
            track_id=bass,
            expected_revision=rev,
            ratio=100,
        )["code"]
        == "invalid_arguments"
    )
    # A target is required, and only one.
    assert (
        error("apply_reverb", ctx, project_id=pid, expected_revision=rev)["code"]
        == "invalid_arguments"
    )
    assert (
        error(
            "apply_reverb",
            ctx,
            project_id=pid,
            track_id=bass,
            session_id=sid,
            expected_revision=rev,
        )["code"]
        == "invalid_arguments"
    )
    added = ok("apply_compression", ctx, project_id=pid, track_id=bass, expected_revision=rev)
    rev = added["revision"]
    for changes in ({"ratio": 100}, {"type": "reverb"}, {"bogus": 1}):
        failure = error(
            "update_effect",
            ctx,
            project_id=pid,
            track_id=bass,
            expected_revision=rev,
            index=0,
            changes=changes,
        )
        assert failure["code"] == "invalid_arguments", changes
    failure = error(
        "update_effect",
        ctx,
        project_id=pid,
        track_id=bass,
        expected_revision=rev,
        index=0,
        effect_type="eq",
        changes={"enabled": False},
    )
    assert failure["code"] == "invalid_arguments"
    failure = error(
        "remove_effect", ctx, project_id=pid, track_id=bass, expected_revision=rev, index=3
    )
    assert failure["code"] == "invalid_arguments"
    # Failed edits change nothing.
    assert revision(ctx, project) == rev


# Renders, comparison, mastering


def test_render_compare_master_and_export(project: dict[str, Any]) -> None:
    ctx = ctx_for(project["id"])
    pid, sid = project["id"], project["session_id"]
    rev = revision(ctx, project)

    preview = ok(
        "render_preview",
        ctx,
        project_id=pid,
        session_id=sid,
        duration_seconds=1.0,
        expected_revision=rev,
    )
    assert preview["finished"] is True
    assert preview["render"]["status"] == "done", preview["render"]["error"]
    assert preview["render"]["file"].startswith("previews/")
    assert preview["render"]["session_revision"] == rev
    assert (Path(project["workspace_path"]) / preview["render"]["file"]).is_file()
    assert preview["analysis"]["duration_seconds"] == pytest.approx(1.0, abs=0.01)
    assert preview["mastering"]["target_lufs"] == -14.0

    mastering = ok(
        "get_mastering_metrics", ctx, project_id=pid, source={"kind": "mix", "session_id": sid}
    )
    assert mastering["metrics"]["true_peak_ceiling_db"] == -1.0
    assert isinstance(mastering["metrics"]["notes"], list)

    comparison = ok(
        "compare_audio_versions",
        ctx,
        project_id=pid,
        a={"kind": "reference", "file_name": "Pro Master.wav"},
        b={"kind": "render", "render_id": preview["render"]["id"]},
    )
    assert comparison["a"] == "reference 'Pro Master.wav'"
    assert "integrated_lufs" in comparison["comparison"]["metrics"]
    assert comparison["comparison"]["band_differences"]

    # Exports need a current revision; a stale one renders nothing.
    stale = error("export_audio", ctx, project_id=pid, session_id=sid, expected_revision=rev + 50)
    assert stale["code"] == "conflict"
    export = ok(
        "export_audio",
        ctx,
        project_id=pid,
        session_id=sid,
        expected_revision=rev,
        format="flac",
        bit_depth=16,
    )
    assert export["render"]["status"] == "done", export["render"]["error"]
    assert export["render"]["file"].startswith("exports/")
    assert export["render"]["file"].endswith(".flac")
    again = ok("get_render", ctx, project_id=pid, render_id=export["render"]["id"])
    assert again["render"] == export["render"]
    # Original files are untouched by everything above.
    originals = Path(project["workspace_path"]) / "originals"
    for track in project["tracks"]:
        assert (originals / track["stored_filename"]).is_file()


def test_unfinished_render_cannot_be_compared(project: dict[str, Any]) -> None:
    ctx = ctx_for(project["id"])
    pid, sid = project["id"], project["session_id"]
    queued = ok(
        "render_preview", ctx, project_id=pid, session_id=sid, duration_seconds=1.0, wait_seconds=0
    )
    if queued["render"]["status"] not in ("done", "failed"):
        failure = error(
            "get_mastering_metrics",
            ctx,
            project_id=pid,
            source={"kind": "render", "render_id": queued["render"]["id"]},
        )
        assert failure["code"] == "invalid_arguments"
    done = ok("get_render", ctx, project_id=pid, render_id=queued["render"]["id"], wait_seconds=60)
    assert done["render"]["status"] == "done"
