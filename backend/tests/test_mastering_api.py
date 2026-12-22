"""Mastering over the API: sessions, chain edits, candidates, exports, and files on disk."""

import hashlib
import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from app.core.config import settings
from app.db.types import utcnow
from app.models import MasteringCandidate, MasteringSession
from app.services import jobs, masters
from tests.audio_signals import SR, silence, sine, write_file
from tests.conftest import TestingSession
from tests.test_mastering_engine import music

Json = dict[str, Any]


@pytest.fixture(autouse=True)
def idle() -> Iterator[None]:
    yield
    masters.wait_idle()
    (settings.data_dir / "mastering_profiles.json").unlink(missing_ok=True)


@pytest.fixture
def project(client: TestClient, tmp_path: Path) -> Json:
    body: Json = client.post("/api/projects", json={"name": "Night Song"}).json()
    path = write_file(tmp_path / "mix.wav", music(8.0))
    response = client.post(
        f"{session_url(body)}/tracks", files=[("files", ("Mix.wav", path.read_bytes()))]
    )
    assert response.status_code == 201, response.text
    body["track"] = response.json()["tracks"][0]
    return body


def session_url(project: Json) -> str:
    return f"/api/projects/{project['id']}/sessions/{project['sessions'][0]['id']}"


def base(project: Json) -> str:
    return f"/api/projects/{project['id']}/mastering"


def workspace(project: Json) -> Path:
    return settings.projects_dir / project["id"]


def start(client: TestClient, project: Json, **options: Any) -> Json:
    options = options or {"track_id": project["track"]["id"]}
    response = client.post(base(project), json=options)
    assert response.status_code == 202, response.text
    masters.wait_idle()
    body: Json = client.get(f"{base(project)}/{response.json()['id']}").json()
    return body


def render(client: TestClient, project: Json, item: Json, **options: Any) -> Json:
    response = client.post(f"{base(project)}/{item['id']}/candidates", json=options)
    assert response.status_code == 202, response.text
    masters.wait_idle()
    return candidate(client, project, response.json()["id"])


def candidate(client: TestClient, project: Json, key: str) -> Json:
    body: Json = client.get(f"/api/projects/{project['id']}/mastering-candidates/{key}").json()
    return body


def export(client: TestClient, project: Json, key: str, **options: Any) -> Json:
    url = f"/api/projects/{project['id']}/mastering-candidates/{key}/exports"
    response = client.post(url, json=options)
    assert response.status_code == 202, response.text
    masters.wait_idle()
    body: Json = client.get(
        f"/api/projects/{project['id']}/mastering-exports/{response.json()['id']}"
    ).json()
    return body


def test_master_a_stereo_track_end_to_end(client: TestClient, project: Json) -> None:
    original = workspace(project) / "originals" / project["track"]["stored_filename"]
    before = hashlib.sha256(original.read_bytes()).hexdigest()

    item = start(client, project)
    assert item["status"] == "ready", item["error"]
    assert item["source_info"]["sha256"] == before
    assert item["source_info"]["sample_rate"] == SR
    assert item["source_analysis"]["base"]["loudness"]["integrated_lufs"] is not None
    assert item["config"]["chain"][-1]["stage"] == "limiting"
    assert item["stale"] is None

    master = render(client, project, item)
    assert master["status"] == "done", master["error"]
    assert not master["outdated"]
    file = workspace(project) / "previews" / "mastering" / item["id"] / f"{master['id']}.flac"
    assert sf.info(file).frames == 8 * SR
    ceiling = item["config"]["targets"]["true_peak_dbtp"]
    assert master["analysis"]["base"]["levels"]["true_peak_dbtp"] <= ceiling + 0.1
    assert master["evaluation"]["status"] in ("passed", "warning")
    assert master["loudness"]["steps"]
    assert "Profile: Balanced" in master["explanation"]
    assert hashlib.sha256(original.read_bytes()).hexdigest() == before

    url = f"/api/projects/{project['id']}/mastering-candidates/{master['id']}"
    audio = client.get(f"{url}/file")
    assert audio.status_code == 200 and audio.content[:4] == b"fLaC"
    assert client.get(f"{url}/waveform?buckets=64").status_code == 200
    assert client.get(f"{base(project)}/{item['id']}/source/file").status_code == 200
    assert client.get(f"{base(project)}/{item['id']}/source/waveform").status_code == 200

    report = client.get(f"{url}/report").json()
    assert report["source"]["sha256"] == before
    assert report["before"]["base"] and report["after"]["base"]
    assert report["covers_full_track"] is True
    json.dumps(report, allow_nan=False)


def test_master_a_session_mix_and_detect_later_changes(client: TestClient, project: Json) -> None:
    item = start(client, project, session_id=project["sessions"][0]["id"], profile="dynamic")
    assert item["status"] == "ready", item["error"]
    assert (workspace(project) / "previews" / "mastering" / item["id"] / "source.wav").is_file()
    master = render(client, project, item)

    track = f"/api/projects/{project['id']}/tracks/{project['track']['id']}"
    assert client.patch(track, json={"gain_db": -3.0}).status_code == 200
    current = client.get(f"{base(project)}/{item['id']}").json()
    assert "changed after this master" in current["stale"]

    url = f"/api/projects/{project['id']}/mastering-candidates/{master['id']}"
    refused = client.post(f"{url}/finalize", json={})
    assert refused.status_code == 409 and "accept_stale" in refused.json()["detail"]
    accepted = client.post(f"{url}/finalize", json={"accept_stale": True})
    assert accepted.status_code == 200 and accepted.json()["finalized_at"]


def test_master_a_finished_render(client: TestClient, project: Json) -> None:
    queued = client.post(f"{session_url(project)}/renders", json={"kind": "export"}).json()
    jobs.wait(queued["id"], timeout=60)
    item = start(client, project, render_id=queued["id"])
    assert item["status"] == "ready", item["error"]
    assert item["source_revision"] is not None


@pytest.mark.parametrize(
    ("payload", "code"),
    [
        ({}, 422),
        ({"track_id": 1, "session_id": 1}, 422),
        ({"track_id": 99_999}, 404),
        ({"render_id": "missing"}, 404),
    ],
)
def test_the_source_must_be_one_existing_item(
    client: TestClient, project: Json, payload: Json, code: int
) -> None:
    assert client.post(base(project), json=payload).status_code == code


def test_unknown_profile_and_missing_reference_are_refused(
    client: TestClient, project: Json
) -> None:
    track = {"track_id": project["track"]["id"]}
    assert client.post(base(project), json={**track, "profile": "nope"}).status_code == 422
    no_reference = client.post(base(project), json={**track, "profile": "reference_match"})
    assert no_reference.status_code == 422
    missing = client.post(base(project), json={**track, "reference_file": "../mix.wav"})
    assert missing.status_code == 404


def test_silence_fails_with_a_reason(client: TestClient, project: Json, tmp_path: Path) -> None:
    path = write_file(tmp_path / "s.wav", silence(3.0, channels=2))
    track = client.post(
        f"{session_url(project)}/tracks", files=[("files", ("Quiet.wav", path.read_bytes()))]
    ).json()["tracks"][0]
    item = start(client, project, track_id=track["id"])
    assert item["status"] == "failed"
    assert "silent" in item["error"].lower()
    assert client.post(f"{base(project)}/{item['id']}/candidates", json={}).status_code == 409


def test_manual_chain_edits_undo_and_conflicts(client: TestClient, project: Json) -> None:
    item = start(client, project)
    url = f"{base(project)}/{item['id']}"
    first = item["config"]["chain"]

    added = client.post(
        f"{url}/effects",
        json={
            "effect": {"type": "gain", "gain_db": -1.0},
            "stage": "input_gain",
            "position": 0,
            "expected_revision": item["revision"],
        },
    )
    assert added.status_code == 200, added.text
    body = added.json()
    gain = body["config"]["chain"][0]
    assert gain["effect"]["gain_db"] == -1.0 and body["revision"] == item["revision"] + 1

    stale = client.patch(
        f"{url}/effects/{gain['id']}",
        json={"changes": {"gain_db": 2.0}, "expected_revision": item["revision"]},
    )
    assert stale.status_code == 409

    bypassed = client.patch(f"{url}/effects/{gain['id']}", json={"changes": {"enabled": False}})
    assert bypassed.json()["config"]["chain"][0]["effect"]["enabled"] is False
    invalid = client.patch(f"{url}/effects/{gain['id']}", json={"changes": {"gain_db": 900}})
    assert invalid.status_code == 422
    retyped = client.patch(f"{url}/effects/{gain['id']}", json={"changes": {"type": "eq"}})
    assert retyped.status_code == 422

    ids = [stage["id"] for stage in bypassed.json()["config"]["chain"]]
    limiter_first = client.put(f"{url}/order", json={"order": [ids[-1], *ids[:-1]]})
    assert limiter_first.status_code == 422
    assert client.put(f"{url}/order", json={"order": ids[:-1]}).status_code == 422
    if len(ids) > 2:
        swapped = [ids[1], ids[0], *ids[2:]]
        moved = client.put(f"{url}/order", json={"order": swapped}).json()
        assert [stage["id"] for stage in moved["config"]["chain"]] == swapped
        client.post(f"{url}/undo", json={})

    assert client.delete(f"{url}/effects/{gain['id']}").json()["config"]["chain"] == first
    undone = client.post(f"{url}/undo", json={}).json()
    assert undone["config"]["chain"][0]["id"] == gain["id"]
    while undone["can_undo"]:
        undone = client.post(f"{url}/undo", json={}).json()
    assert undone["config"]["chain"] == first
    assert client.post(f"{url}/undo", json={}).status_code == 409


def test_a_session_can_be_saved_as_a_custom_profile(client: TestClient, project: Json) -> None:
    item = start(client, project, track_id=project["track"]["id"], controls={"bass": 1.0})
    url = f"{base(project)}/{item['id']}"
    client.patch(f"{url}/targets", json={"integrated_lufs": -11.0, "true_peak_dbtp": -1.5})
    saved = client.post(f"{url}/profile", json={"name": "My sound"})
    assert saved.status_code == 201
    body = saved.json()
    assert (body["target_lufs"], body["true_peak_ceiling_db"]) == (-11.0, -1.5)
    assert body["tone"]["bass_db"] == 2.0 and body["built_in"] is False
    names = [p["name"] for p in client.get("/api/mastering/profiles").json()]
    assert "My sound" in names
    assert client.post(f"{url}/profile", json={"name": "balanced"}).status_code == 422
    assert client.delete("/api/mastering/profiles/My sound").status_code == 204


def test_targets_set_by_hand_survive_unrelated_edits(client: TestClient, project: Json) -> None:
    item = start(client, project, track_id=project["track"]["id"], profile="balanced")
    url = f"{base(project)}/{item['id']}"
    mine = {
        "integrated_lufs": None,
        "true_peak_dbtp": -2.0,
        "max_limiter_reduction_db": 1.5,
        "max_crest_loss_db": 6.0,
    }
    client.patch(f"{url}/targets", json=mine)

    def generate(**body: Any) -> Json:
        response = client.post(f"{url}/generate", json=body)
        assert response.status_code == 200, response.text
        targets: Json = response.json()["config"]["targets"]
        assert response.json()["config"]["chain"][-1]["effect"]["ceiling_db"] == -2.0
        return targets

    warm = generate(controls={"warmth": 0.5})
    assert {key: warm[key] for key in mine} == mine
    options = generate(reference_options={"tonal_intensity": 0.3})
    assert {key: options[key] for key in mine} == mine

    # The loudness control and a louder profile are about loudness, so they do move it.
    louder = generate(controls={"warmth": 0.5, "loudness": 0.5})
    assert louder["integrated_lufs"] == -12.0
    assert louder["true_peak_dbtp"] == -2.0 and louder["max_crest_loss_db"] == 6.0
    loud = generate(profile="loud", controls={})
    assert loud["integrated_lufs"] == -9.5 and loud["true_peak_dbtp"] == -2.0

    versions = client.post(f"{url}/alternatives", json={"profiles": ["dynamic", "balanced"]})
    assert versions.status_code == 202, versions.text
    detail = client.get(url).json()
    assert detail["candidates"]
    for candidate in detail["candidates"]:
        report = client.get(
            f"/api/projects/{project['id']}/mastering-candidates/{candidate['id']}"
        ).json()
        assert report["config"]["targets"]["true_peak_dbtp"] == -2.0


def test_reset_returns_an_effect_to_its_generated_settings(
    client: TestClient, project: Json
) -> None:
    item = start(client, project)
    url = f"{base(project)}/{item['id']}"
    limiter = item["config"]["chain"][-1]
    changed = client.patch(
        f"{url}/effects/{limiter['id']}", json={"changes": {"input_gain_db": 9.0}}
    )
    assert changed.json()["config"]["chain"][-1] != limiter
    reset = client.post(f"{url}/effects/{limiter['id']}/reset", json={})
    assert reset.json()["config"]["chain"][-1] == limiter
    added = client.post(
        f"{url}/effects", json={"effect": {"type": "reverb"}, "stage": "tonal_enhancement"}
    ).json()["config"]["chain"]
    mine = next(s for s in added if s["effect"]["type"] == "reverb")
    refused = client.post(f"{url}/effects/{mine['id']}/reset", json={})
    assert refused.status_code == 422


def test_targets_and_controls_rebuild_the_chain(client: TestClient, project: Json) -> None:
    item = start(client, project)
    url = f"{base(project)}/{item['id']}"
    master = render(client, project, item)
    changed = client.patch(
        f"{url}/targets", json={"integrated_lufs": -18.0, "true_peak_dbtp": -2.0}
    ).json()
    assert changed["config"]["targets"]["integrated_lufs"] == -18.0
    assert changed["config"]["chain"][-1]["effect"]["ceiling_db"] == -2.0
    assert changed["candidates"][0]["outdated"] is True

    quieter = render(client, project, changed)
    lufs = quieter["analysis"]["base"]["loudness"]["integrated_lufs"]
    assert abs(lufs + 18.0) <= 0.5
    assert quieter["analysis"]["base"]["levels"]["true_peak_dbtp"] <= -1.9

    warm = client.post(f"{url}/generate", json={"profile": "warm"}).json()
    assert warm["profile"] == "warm" and warm["config"]["profile"] == "warm"

    compare = client.get(
        f"/api/projects/{project['id']}/mastering-candidates/{quieter['id']}/compare",
        params={"other": master["id"]},
    )
    assert compare.status_code == 200, compare.text


def test_alternatives_render_one_after_another(client: TestClient, project: Json) -> None:
    item = start(client, project)
    response = client.post(f"{base(project)}/{item['id']}/alternatives", json={})
    assert response.status_code == 202, response.text
    masters.wait_idle()
    rows = client.get(f"{base(project)}/{item['id']}").json()["candidates"]
    assert [row["status"] for row in rows] == ["done"] * 3
    assert {row["config"]["profile"] for row in rows} == {"dynamic", "balanced", "loud"}
    ordered = sorted(rows, key=lambda row: row["finished_at"])
    assert [row["id"] for row in ordered] == [row["id"] for row in response.json()]


def test_region_preview_is_labelled_and_cannot_be_exported(
    client: TestClient, project: Json
) -> None:
    item = start(client, project)
    preview = render(client, project, item, start_seconds=3.0, duration_seconds=2.0)
    assert preview["status"] == "done", preview["error"]
    assert preview["evaluation"] is None
    assert preview["analysis"]["base"]["duration_seconds"] == pytest.approx(2.0, abs=0.01)
    url = f"/api/projects/{project['id']}/mastering-candidates/{preview['id']}"
    assert client.post(f"{url}/exports", json={}).status_code == 409
    assert client.post(f"{url}/finalize", json={}).status_code == 409
    beyond = client.post(
        f"{base(project)}/{item['id']}/candidates",
        json={"start_seconds": 60.0, "duration_seconds": 2.0},
    )
    assert beyond.status_code == 422


@pytest.mark.parametrize(
    ("options", "suffix", "rate", "depth"),
    [
        ({"format": "wav", "bit_depth": 16, "sample_rate": 44_100}, ".wav", 44_100, 16),
        ({"format": "wav", "bit_depth": 32}, ".wav", SR, 32),
        ({"format": "flac", "bit_depth": 24, "sample_rate": 96_000}, ".flac", 96_000, 24),
        ({"format": "mp3"}, ".mp3", SR, None),
    ],
)
def test_exports_are_verified_files(
    client: TestClient, project: Json, options: Json, suffix: str, rate: int, depth: int | None
) -> None:
    item = start(client, project)
    master = render(client, project, item)
    done = export(client, project, master["id"], file_name="My Song", title="My Song", **options)
    assert done["status"] == "done", done["error"]
    path = workspace(project) / "exports" / f"My Song{suffix}"
    assert Path(done["file_path"]) == path.resolve()
    facts = done["verification"]
    assert facts["sample_rate"] == rate and facts["bit_depth"] == depth
    assert facts["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert facts["duration_seconds"] == pytest.approx(8.0, abs=0.1)
    if suffix != ".mp3":
        assert facts["true_peak_dbtp"] <= item["config"]["targets"]["true_peak_dbtp"] + 0.1
    again = export(client, project, master["id"], file_name="My Song", **options)
    assert again["file_name"] == f"My Song (2){suffix}"
    download = client.get(f"/api/projects/{project['id']}/mastering-exports/{done['id']}/file")
    assert download.content == path.read_bytes()


def test_export_matches_the_candidate(client: TestClient, project: Json) -> None:
    item = start(client, project)
    master = render(client, project, item)
    client.post(f"{base(project)}/{item['id']}/generate", json={"profile": "loud"})
    done = export(client, project, master["id"], format="wav", bit_depth=24)
    exported, _ = sf.read(done["file_path"])
    folder = workspace(project) / "previews" / "mastering" / item["id"]
    preview, _ = sf.read(folder / f"{master['id']}.flac")
    assert np.max(np.abs(exported - preview)) < 1e-6


def test_export_requests_are_validated(client: TestClient, project: Json) -> None:
    item = start(client, project)
    master = render(client, project, item)
    url = f"/api/projects/{project['id']}/mastering-candidates/{master['id']}/exports"
    for payload in (
        {"format": "flac", "bit_depth": 32},
        {"format": "mp3", "sample_rate": 96_000},
        {"file_name": "../escape"},
        {"format": "ogg"},
    ):
        assert client.post(url, json=payload).status_code == 422, payload
    assert not list((workspace(project) / "exports").iterdir())


def test_full_disk_fails_cleanly(
    client: TestClient, project: Json, monkeypatch: pytest.MonkeyPatch
) -> None:
    item = start(client, project)

    class Usage:
        free = 1024

    monkeypatch.setattr(masters.shutil, "disk_usage", lambda _path: Usage)
    failed = render(client, project, item)
    assert failed["status"] == "failed" and "disk space" in failed["error"]
    folder = workspace(project) / "previews" / "mastering" / item["id"]
    assert not list(folder.glob("*.flac"))


def test_cancel_stops_a_running_candidate(
    client: TestClient, project: Json, monkeypatch: pytest.MonkeyPatch
) -> None:
    item = start(client, project)
    real = masters.mastering.render_master

    def cancel_midway(*args: Any, check: Any, **kwargs: Any) -> Any:
        with TestingSession() as db:
            row = db.query(MasteringCandidate).one()
            masters.cancel(db, row)
        return real(*args, check=check, **kwargs)

    monkeypatch.setattr(masters.mastering, "render_master", cancel_midway)
    stopped = render(client, project, item)
    assert stopped["status"] == "cancelled" and stopped["error"] is None
    folder = workspace(project) / "previews" / "mastering" / item["id"]
    assert not list(folder.glob("*.flac"))
    url = f"/api/projects/{project['id']}/mastering-candidates/{stopped['id']}/cancel"
    assert client.post(url).status_code == 409


def test_work_of_a_dead_server_is_marked_failed(client: TestClient, project: Json) -> None:
    item = start(client, project)
    with TestingSession() as db:
        db.add(
            MasteringCandidate(
                mastering_id=item["id"],
                name="Lost",
                status="running",
                settings_revision=1,
                config=item["config"],
                explanation="",
                worker_pid=2**22 + 1,
                created_at=utcnow(),
            )
        )
        db.commit()
    row = client.get(f"{base(project)}/{item['id']}").json()["candidates"][0]
    assert row["status"] == "failed" and "Interrupted" in row["error"]
    assert os.getpid() != 2**22 + 1


def test_a_changed_source_file_is_refused(client: TestClient, project: Json) -> None:
    item = start(client, project)
    path = workspace(project) / "originals" / project["track"]["stored_filename"]
    path.chmod(0o644)
    write_file(path, sine(440.0, 8.0, channels=2))
    failed = render(client, project, item)
    assert failed["status"] == "failed" and "changed on disk" in failed["error"]


def test_projects_are_isolated(client: TestClient, project: Json) -> None:
    item = start(client, project)
    master = render(client, project, item)
    other = client.post("/api/projects", json={"name": "Other"}).json()["id"]
    assert client.get(f"/api/projects/{other}/mastering/{item['id']}").status_code == 404
    found = client.get(f"/api/projects/{other}/mastering-candidates/{master['id']}")
    assert found.status_code == 404


def test_delete_removes_previews_and_keeps_exports(client: TestClient, project: Json) -> None:
    item = start(client, project)
    master = render(client, project, item)
    done = export(client, project, master["id"])
    assert client.delete(f"{base(project)}/{item['id']}").status_code == 204
    assert not (workspace(project) / "previews" / "mastering" / item["id"]).exists()
    assert Path(done["file_path"]).is_file()
    with TestingSession() as db:
        assert db.query(MasteringSession).count() == 0


def test_reference_import_comparison_and_matching(
    client: TestClient, project: Json, tmp_path: Path
) -> None:
    path = write_file(tmp_path / "ref.wav", music(8.0, level=0.5, seed=9))
    url = f"/api/projects/{project['id']}/references"
    first = client.post(url, files={"file": ("Hit Song.wav", path.read_bytes())})
    assert first.status_code == 201, first.text
    name = first.json()["file_name"]
    second = client.post(url, files={"file": ("Hit Song.wav", path.read_bytes())}).json()
    assert second["file_name"] != name
    assert client.post(url, files={"file": ("x.wav", b"not audio")}).status_code == 422
    assert client.post(url, files={"file": ("x.txt", b"text")}).status_code == 422
    assert {r["file_name"] for r in client.get(url).json()} == {name, second["file_name"]}
    for part in ("analysis", "file", "waveform"):
        assert client.get(f"{url}/{name}/{part}").status_code == 200
    assert client.get(f"{url}/missing.wav/analysis").status_code == 404

    item = start(
        client,
        project,
        track_id=project["track"]["id"],
        profile="reference_match",
        reference_file=name,
    )
    assert item["status"] == "ready", item["error"]
    comparison = client.get(f"{base(project)}/{item['id']}/reference-comparison")
    assert comparison.status_code == 200, comparison.text


def test_custom_profiles_are_saved_on_this_machine(client: TestClient, project: Json) -> None:
    profiles = client.get("/api/mastering/profiles").json()
    assert {"balanced", "streaming", "dynamic", "loud", "warm"} <= {p["name"] for p in profiles}
    mine = {k: v for k, v in profiles[0].items() if k != "built_in"}
    assert client.put("/api/mastering/profiles", json=mine).status_code == 422
    mine["name"] = "my_sound"
    saved = client.put("/api/mastering/profiles", json=mine)
    assert saved.status_code == 200 and saved.json()["built_in"] is False
    assert (settings.data_dir / "mastering_profiles.json").is_file()
    item = start(client, project, track_id=project["track"]["id"], profile="my_sound")
    assert item["profile"] == "my_sound"
    assert client.delete("/api/mastering/profiles/my_sound").status_code == 204
    assert client.delete("/api/mastering/profiles/balanced").status_code == 404
