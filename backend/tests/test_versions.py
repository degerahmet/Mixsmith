"""Version history: recording, branches, restore, previews, comparison, and cleanup."""

import hashlib
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.models import AudioSession, SessionRevision
from app.services import history, jobs
from tests.agent_helpers import plan_answer, run
from tests.audio_signals import SR, impulse, silence, sine, write_file
from tests.conftest import TestingSession

COMPRESSOR = {"type": "compressor", "threshold_db": -20.0, "ratio": 3.0}


def base(studio: dict[str, Any]) -> str:
    return f"/api/projects/{studio['id']}/sessions/{studio['session_id']}"


def listing(client: TestClient, studio: dict[str, Any]) -> dict[str, Any]:
    response = client.get(f"{base(studio)}/revisions")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def tracks_of(client: TestClient, studio: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {t["name"]: t for t in client.get(f"{base(studio)}/tracks").json()}


def edit(client: TestClient, studio: dict[str, Any], name: str, **changes: Any) -> None:
    track_id = tracks_of(client, studio)[name]["id"]
    response = client.patch(f"/api/projects/{studio['id']}/tracks/{track_id}", json=changes)
    assert response.status_code == 200, response.text


def restore(
    client: TestClient, studio: dict[str, Any], revision: dict[str, Any], **extra: Any
) -> Any:
    body = {"expected_revision": listing(client, studio)["session_revision"], **extra}
    return client.post(f"{base(studio)}/revisions/{revision['id']}/restore", json=body)


def preview(client: TestClient, studio: dict[str, Any], revision: dict[str, Any]) -> dict[str, Any]:
    response = client.post(f"{base(studio)}/revisions/{revision['id']}/preview")
    assert response.status_code == 202, response.text
    jobs.wait(response.json()["id"], timeout=60)
    body: dict[str, Any] = client.get(
        f"/api/projects/{studio['id']}/renders/{response.json()['id']}"
    ).json()
    assert body["status"] == "done", body["error"]
    return body


def originals(studio: dict[str, Any]) -> dict[str, str]:
    folder = Path(studio["workspace_path"]) / "originals"
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.iterdir()}


# Recording


def test_import_is_the_baseline_and_edits_link_to_their_parent(
    client: TestClient, studio: dict[str, Any]
) -> None:
    edit(client, studio, "Vocals", gain_db=-3.0)
    edit(client, studio, "Drums", effects=[COMPRESSOR])
    client.put(f"{base(studio)}/master", json={"gain_db": -1.0, "effects": []})

    items = listing(client, studio)["items"]
    assert [i["summary"] for i in items] == [
        "Master: gain 0 → -1 dB",
        "Drums: added compressor",
        "Vocals: gain 0 → -3 dB",
        "Added 3 tracks",
    ]
    assert items[-1]["kind"] == "import" and items[-1]["parent_id"] is None
    assert [i["parent_id"] for i in items[:-1]] == [i["id"] for i in items[1:]]
    assert [i["is_current"] for i in items] == [True, False, False, False]
    assert all(i["author"] == "user" for i in items)

    detail = client.get(f"{base(studio)}/revisions/{items[0]['id']}").json()
    drums = next(t for t in detail["state"]["tracks"] if t["name"] == "Drums")
    assert drums["effects"][0]["threshold_db"] == -20.0
    assert drums["sha256"] == studio["tracks"]["Drums"]["sha256"]


def test_repeated_moves_of_one_fader_are_one_edit(
    client: TestClient, studio: dict[str, Any]
) -> None:
    for gain in (-1.0, -2.0, -3.0):
        edit(client, studio, "Vocals", gain_db=gain)
    items = listing(client, studio)["items"]
    assert [i["summary"] for i in items] == ["Vocals: gain 0 → -3 dB", "Added 3 tracks"]
    assert items[0]["number"] == listing(client, studio)["session_revision"]

    # Another control, or a switch, is a separate edit even right away.
    edit(client, studio, "Vocals", pan=0.5)
    edit(client, studio, "Vocals", mute=True)
    edit(client, studio, "Vocals", mute=False)
    assert len(listing(client, studio)["items"]) == 5


def test_a_gesture_that_ends_where_it_began_leaves_nothing(
    client: TestClient, studio: dict[str, Any]
) -> None:
    edit(client, studio, "Vocals", gain_db=-1.0)
    edit(client, studio, "Vocals", gain_db=0.0)
    edit(client, studio, "Vocals", gain_db=0.0)
    assert len(listing(client, studio)["items"]) == 1


def test_an_older_or_used_entry_is_never_merged_into(
    client: TestClient, studio: dict[str, Any]
) -> None:
    edit(client, studio, "Vocals", gain_db=-1.0)
    with TestingSession() as db:
        row = history.head(db, studio["session_id"])
        assert row is not None
        row.updated_at -= timedelta(seconds=history.MERGE_SECONDS + 1)
        db.commit()
    edit(client, studio, "Vocals", gain_db=-2.0)
    items = listing(client, studio)["items"]
    assert len(items) == 3

    preview(client, studio, items[0])
    edit(client, studio, "Vocals", gain_db=-4.0)
    after = listing(client, studio)["items"]
    assert len(after) == 4
    assert after[1]["changes"] == items[0]["changes"]


def test_a_stale_write_leaves_no_entry(client: TestClient, studio: dict[str, Any]) -> None:
    before = listing(client, studio)["total"]
    with TestingSession() as db:
        session = db.get(AudioSession, studio["session_id"])
        assert session is not None
        from app.services import sessions

        with pytest.raises(sessions.RevisionConflictError):
            sessions.bump_revision(db, session, expected=99)
        db.commit()
    assert listing(client, studio)["total"] == before


def test_sessions_from_before_history_get_a_baseline(
    client: TestClient, studio: dict[str, Any]
) -> None:
    with TestingSession() as db:
        db.query(SessionRevision).delete()
        db.commit()
    edit(client, studio, "Bass", gain_db=2.0)
    items = listing(client, studio)["items"]
    assert [i["kind"] for i in items] == ["edit", "baseline"]
    detail = client.get(f"{base(studio)}/revisions/{items[1]['id']}").json()
    assert next(t for t in detail["state"]["tracks"] if t["name"] == "Bass")["gain_db"] == 0.0


def test_agent_changes_are_one_explained_entry(
    client: TestClient, studio: dict[str, Any], fakes: Any, orchestrator: Any
) -> None:
    vocals, bass = studio["tracks"]["Vocals"]["id"], studio["tracks"]["Bass"]["id"]
    fakes["local"].answers.append(
        plan_answer(
            [
                {"tool": "set_track_gain", "arguments": {"track_id": vocals, "gain_db": 1.5}},
                {"tool": "set_track_gain", "arguments": {"track_id": bass, "gain_db": -1.5}},
            ],
            summary="Lift the vocal over the bass.",
        )
    )
    body = run(client, studio["id"], "Balance the vocals against the bass in this mix")
    assert body["state"] == "completed", body["error"]
    items = [i for i in listing(client, studio)["items"] if i["author"] == "agent"]
    assert len(items) == 1
    assert items[0]["execution_id"] == body["id"]
    assert items[0]["explanation"] == "Lift the vocal over the bass."
    assert sorted(items[0]["changes"]) == ["Bass: gain 0 → -1.5 dB", "Vocals: gain 0 → 1.5 dB"]

    reverted = client.post(f"/api/projects/{studio['id']}/agent/executions/{body['id']}/revert")
    assert reverted.status_code == 200, reverted.text
    newest = listing(client, studio)["items"]
    assert newest[0]["kind"] == "restore"
    assert newest[0]["parent_id"] == newest[-1]["id"]


# Restore


def test_restore_adds_a_branch_and_keeps_later_work(
    client: TestClient, studio: dict[str, Any]
) -> None:
    files = originals(studio)
    edit(client, studio, "Vocals", gain_db=-3.0)
    edit(client, studio, "Drums", pan=0.4)
    later, _, baseline = listing(client, studio)["items"]

    response = restore(client, studio, baseline)
    assert response.status_code == 200, response.text
    assert tracks_of(client, studio)["Vocals"]["gain_db"] == 0.0

    edit(client, studio, "Bass", gain_db=1.0)
    items = {i["summary"]: i for i in listing(client, studio)["items"]}
    assert len(items) == 5
    assert items["Bass: gain 0 → 1 dB"]["parent_id"] == response.json()["revision"]["id"]
    assert response.json()["revision"]["parent_id"] == baseline["id"]
    assert items["Drums: pan 0 → 0.4"]["on_current_branch"] is False
    assert items["Added 3 tracks"]["on_current_branch"] is True

    # The abandoned branch is still there to go back to.
    assert restore(client, studio, later).status_code == 200
    now = tracks_of(client, studio)
    assert (now["Vocals"]["gain_db"], now["Drums"]["pan"], now["Bass"]["gain_db"]) == (-3, 0.4, 0)
    assert originals(studio) == files


def test_restore_refuses_stale_requests_and_repeats_safely(
    client: TestClient, studio: dict[str, Any]
) -> None:
    edit(client, studio, "Vocals", gain_db=-3.0)
    page = listing(client, studio)
    baseline = page["items"][-1]
    stale = restore(client, studio, baseline, expected_revision=page["session_revision"] - 1)
    assert stale.status_code == 409
    assert tracks_of(client, studio)["Vocals"]["gain_db"] == -3.0

    request = {"expected_revision": page["session_revision"], "request_id": "retry-me-1"}
    first = restore(client, studio, baseline, **request)
    again = restore(client, studio, baseline, **request)
    assert first.status_code == again.status_code == 200
    assert first.json()["revision"]["id"] == again.json()["revision"]["id"]
    assert listing(client, studio)["total"] == 3

    same = restore(client, studio, baseline)
    assert same.status_code == 409 and "already matches" in same.json()["detail"]


def test_restore_brings_back_a_deleted_track(client: TestClient, studio: dict[str, Any]) -> None:
    files = originals(studio)
    edit(client, studio, "Vocals", gain_db=-3.0)
    wanted = listing(client, studio)["items"][0]
    old_id = tracks_of(client, studio)["Vocals"]["id"]
    client.delete(f"/api/projects/{studio['id']}/tracks/{old_id}")
    assert "Vocals" not in tracks_of(client, studio)
    assert listing(client, studio)["items"][0]["summary"] == "Removed track Vocals"

    # The old version can be heard before restoring it, from the trashed original.
    assert preview(client, studio, wanted)["analysis"]["loudness"]["integrated_lufs"] is not None

    response = restore(client, studio, wanted)
    assert response.status_code == 200, response.text
    vocals = tracks_of(client, studio)["Vocals"]
    assert vocals["gain_db"] == -3.0
    assert vocals["id"] != old_id
    assert originals(studio) == files


def test_restore_reports_an_original_that_is_gone(
    client: TestClient, studio: dict[str, Any]
) -> None:
    edit(client, studio, "Drums", gain_db=-2.0)
    edit(client, studio, "Bass", gain_db=-2.0)
    wanted = listing(client, studio)["items"][1]
    vocals = tracks_of(client, studio)["Vocals"]
    (Path(studio["workspace_path"]) / "originals" / vocals["stored_filename"]).unlink()

    refused = restore(client, studio, wanted)
    assert refused.status_code == 409 and "'Vocals'" in refused.json()["detail"]
    assert tracks_of(client, studio)["Bass"]["gain_db"] == -2.0

    partial = restore(client, studio, wanted, skip_missing=True)
    assert partial.status_code == 200
    assert partial.json()["missing_tracks"] == ["Vocals"]
    assert set(tracks_of(client, studio)) == {"Drums", "Bass"}


def test_versions_are_isolated_between_projects(client: TestClient, studio: dict[str, Any]) -> None:
    other = client.post("/api/projects", json={"name": "Other"}).json()
    url = f"/api/projects/{other['id']}/sessions/{other['sessions'][0]['id']}/revisions"
    mine = listing(client, studio)["items"][0]["id"]
    assert client.get(url).json()["items"] == []
    assert client.get(f"{url}/{mine}").status_code == 404
    assert client.post(f"{url}/{mine}/restore", json={"expected_revision": 1}).status_code == 404
    assert client.post(f"{url}/{mine}/preview").status_code == 404
    assert client.get(f"{url}/compare", params={"a": mine, "b": mine}).status_code == 404


# Naming and decisions


def test_label_and_decision_do_not_touch_the_state(
    client: TestClient, studio: dict[str, Any]
) -> None:
    item = listing(client, studio)["items"][0]
    url = f"{base(studio)}/revisions/{item['id']}"
    before = client.get(url).json()["state"]
    body = client.patch(url, json={"label": " First take ", "decision": "accepted"}).json()
    assert (body["label"], body["decision"]) == ("First take", "accepted")
    assert client.patch(url, json={"decision": None}).json()["label"] == "First take"
    assert client.get(url).json()["state"] == before
    assert client.patch(url, json={"state": {}}).status_code == 422


# Previews and comparison


def test_compare_two_previews_and_match_loudness(
    client: TestClient, studio: dict[str, Any]
) -> None:
    baseline = listing(client, studio)["items"][0]
    client.put(f"{base(studio)}/master", json={"gain_db": -6.0, "effects": []})
    quiet = listing(client, studio)["items"][0]
    params = {"a": baseline["id"], "b": quiet["id"]}
    early = client.get(f"{base(studio)}/revisions/compare", params=params).json()
    assert early["playable"] is False and "A and B" in early["reason"]
    assert early["loudness_match"]["available"] is False

    loud_render = preview(client, studio, baseline)
    preview(client, studio, quiet)
    body = client.get(f"{base(studio)}/revisions/compare", params=params).json()
    assert body["playable"] is True
    assert body["changes"] == ["Master: gain 0 → -6 dB"]
    match = body["loudness_match"]
    assert match["available"] and match["attenuate"] == "a"
    assert match["db"] == pytest.approx(6.0, abs=0.05)
    peak = next(m for m in body["metrics"] if m["name"] == "true_peak_dbtp")
    assert peak["delta"] == pytest.approx(-6.0, abs=0.05)
    # A second request reuses the finished preview.
    assert preview(client, studio, baseline)["id"] == loud_render["id"]


def test_silence_has_no_loudness_match(client: TestClient, tmp_path: Path) -> None:
    project = client.post("/api/projects", json={"name": "Quiet"}).json()
    project["session_id"] = project["sessions"][0]["id"]
    quiet = write_file(tmp_path / "s.wav", silence(2.0, channels=2))
    client.post(f"{base(project)}/tracks", files=[("files", ("s.wav", quiet.read_bytes()))])
    item = listing(client, project)["items"][0]
    preview(client, project, item)
    match = client.get(
        f"{base(project)}/revisions/compare", params={"a": item["id"], "b": item["id"]}
    ).json()["loudness_match"]
    assert match["available"] is False and "silent" in match["reason"]


def test_a_missing_preview_can_be_regenerated_identically(
    client: TestClient, studio: dict[str, Any]
) -> None:
    item = listing(client, studio)["items"][0]
    first = preview(client, studio, item)
    content = Path(first["file_path"]).read_bytes()
    Path(first["file_path"]).unlink()
    edit(client, studio, "Vocals", gain_db=-9.0)

    listed = listing(client, studio)["items"][1]
    assert listed["preview"]["state"] == "missing"
    assert listed["metrics"]["integrated_lufs"] is not None
    second = preview(client, studio, item)
    assert second["id"] != first["id"]
    assert Path(second["file_path"]).read_bytes() == content
    assert listing(client, studio)["items"][1]["preview"]["state"] == "ready"


def test_cleanup_deletes_only_unused_previews(client: TestClient, studio: dict[str, Any]) -> None:
    def make(**options: Any) -> dict[str, Any]:
        queued = client.post(f"{base(studio)}/renders", json=options).json()
        jobs.wait(queued["id"], timeout=60)
        body: dict[str, Any] = client.get(
            f"/api/projects/{studio['id']}/renders/{queued['id']}"
        ).json()
        return body

    superseded = make(kind="preview")
    liked = make(kind="preview")
    current = make(kind="preview")
    excerpt = make(kind="preview", duration_seconds=0.5)
    url = f"/api/projects/{studio['id']}/feedback/render/{liked['id']}"
    assert client.put(url, json={"rating": "like"}).status_code == 200
    mastered = make(kind="preview")
    started = client.post(
        f"/api/projects/{studio['id']}/mastering", json={"render_id": mastered["id"]}
    )
    assert started.status_code in (200, 201, 202), started.text
    export = make(kind="export")

    # The export is the newest whole render, so it stands for the version; the preview it
    # superseded goes as well.
    unused = {superseded["id"], current["id"], excerpt["id"]}
    dry = client.post(f"{base(studio)}/previews/cleanup").json()
    assert dry["dry_run"] is True and set(dry["render_ids"]) == unused and dry["bytes"] > 0
    assert Path(superseded["file_path"]).is_file()

    client.post(f"{base(studio)}/previews/cleanup", params={"dry_run": False})
    assert not Path(superseded["file_path"]).exists()
    assert Path(mastered["file_path"]).is_file()
    assert Path(liked["file_path"]).is_file() and Path(export["file_path"]).is_file()
    assert client.post(f"{base(studio)}/previews/cleanup").json()["render_ids"] == []


def test_effects_add_no_latency_so_versions_line_up(client: TestClient, tmp_path: Path) -> None:
    """An impulse stays on its sample through every effect type, so A/B needs no offset."""
    import soundfile as sf

    project = client.post("/api/projects", json={"name": "Latency"}).json()
    project["session_id"] = project["sessions"][0]["id"]
    click = write_file(tmp_path / "click.wav", impulse(1.0, 0.5, amplitude=0.5))
    client.post(f"{base(project)}/tracks", files=[("files", ("click.wav", click.read_bytes()))])
    chain = [
        {"type": "eq", "bands": [{"frequency_hz": 3000, "gain_db": 3}]},
        COMPRESSOR,
        {"type": "saturation"},
        {"type": "limiter", "ceiling_db": -1.0},
    ]
    capabilities = client.get("/api/audio/capabilities").json()
    assert {"compressor", "limiter", "saturation"} <= set(map(str, capabilities["effects"]))
    response = client.put(f"{base(project)}/master", json={"gain_db": 0, "effects": chain})
    assert response.status_code == 200, response.text
    for item in listing(client, project)["items"]:
        audio, rate = sf.read(preview(client, project, item)["file_path"])
        assert rate == SR
        assert abs(int(abs(audio[:, 0]).argmax()) - SR // 2) <= 1


def test_complete_flow_from_import_to_export(client: TestClient, studio: dict[str, Any]) -> None:
    """Import, two previews, compare, feedback, restore, reload, export."""
    files = originals(studio)
    baseline = listing(client, studio)["items"][0]
    preview(client, studio, baseline)
    edit(client, studio, "Vocals", effects=[{"type": "reverb"}])
    wet = listing(client, studio)["items"][0]
    wet_render = preview(client, studio, wet)
    params = {"a": baseline["id"], "b": wet["id"]}
    assert client.get(f"{base(studio)}/revisions/compare", params=params).json()["playable"]

    saved = client.put(
        f"/api/projects/{studio['id']}/feedback/render/{wet_render['id']}",
        json={"rating": "dislike", "comment": "Too wet", "wishes": ["reverb:less"]},
    ).json()
    assert saved["revision_id"] == wet["id"]
    client.patch(f"{base(studio)}/revisions/{wet['id']}", json={"decision": "rejected"})
    assert restore(client, studio, baseline).status_code == 200

    # A new client is a new set of requests against what was stored on disk.
    items = listing(client, studio)["items"]
    assert [i["decision"] for i in items] == [None, "rejected", None]
    assert client.get(f"/api/projects/{studio['id']}/feedback").json()[0]["comment"] == "Too wet"

    queued = client.post(f"{base(studio)}/renders", json={"kind": "export"}).json()
    jobs.wait(queued["id"], timeout=60)
    done = client.get(f"/api/projects/{studio['id']}/renders/{queued['id']}").json()
    assert done["status"] == "done" and Path(done["file_path"]).is_file()
    assert originals(studio) == files


def test_a_new_track_goes_to_the_end(client: TestClient, tmp_path: Path) -> None:
    project = client.post("/api/projects", json={"name": "Order"}).json()
    project["session_id"] = project["sessions"][0]["id"]
    data = write_file(tmp_path / "a.wav", sine(seconds=0.2)).read_bytes()
    for name in ("a.wav", "b.wav", "c.wav"):
        client.post(f"{base(project)}/tracks", files=[("files", (name, data))])
    assert [t["position"] for t in tracks_of(client, project).values()] == [0, 1, 2]
