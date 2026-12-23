"""Vocal separation: jobs, new tracks, exact sums, cancelling, and failures.

The model is replaced by a small script with the same command line and output as
separator/worker.py, so the real process handling runs without the optional download.
"""

import hashlib
import os
import subprocess
import sys
import time
from collections.abc import Callable
from io import BytesIO
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from app.audio import io, separation
from app.audio.types import AudioBuffer
from app.core.config import settings
from app.services import jobs, separations
from app.services import tracks as track_service
from separator import download_model
from tests.audio_signals import sine, write_file

# Takes 40 % of the signal as "vocals".
FAKE_WORKER = """
import json, sys
import soundfile as sf
source, target = sys.argv[1:3]
audio, rate = sf.read(source, dtype="float32", always_2d=True)
assert rate == 44100 and audio.shape[1] == 2
print(json.dumps({"stage": "loading"}), flush=True)
print("noise from a library", flush=True)
print(json.dumps({"stage": "separating", "progress": 0.5}), flush=True)
sf.write(target, audio * 0.4, rate, subtype="FLOAT")
"""
WAITING_WORKER = (
    "import json, sys, time\n"
    'print(json.dumps({"stage": "separating", "progress": 0.25}), flush=True)\n'
    "time.sleep(60)\n"
)

Install = Callable[[str], None]


@pytest.fixture
def install(monkeypatch: pytest.MonkeyPatch) -> Install:
    def _install(code: str) -> None:
        monkeypatch.setattr(separation, "problem", lambda: None)
        monkeypatch.setattr(
            separation,
            "_command",
            lambda source, target: [sys.executable, "-c", code, str(source), str(target)],
        )

    return _install


def make_project(
    client: TestClient, tmp_path: Path, audio: AudioBuffer, sample_rate: int = 48_000
) -> dict[str, Any]:
    body: dict[str, Any] = client.post("/api/projects", json={"name": "Night Song"}).json()
    path = write_file(tmp_path / "Song.wav", audio, sample_rate=sample_rate)
    response = client.post(
        f"{session_url(body)}/tracks", files=[("files", ("Song.wav", path.read_bytes()))]
    )
    assert response.status_code == 201, response.text
    body["track"] = response.json()["tracks"][0]
    return body


@pytest.fixture
def project(client: TestClient, tmp_path: Path) -> dict[str, Any]:
    return make_project(client, tmp_path, sine(440.0, 1.5, amplitude=0.98, channels=2))


def session_url(project: dict[str, Any]) -> str:
    return f"/api/projects/{project['id']}/sessions/{project['sessions'][0]['id']}"


def start(client: TestClient, project: dict[str, Any]) -> dict[str, Any]:
    response = client.post(
        f"/api/projects/{project['id']}/tracks/{project['track']['id']}/separations"
    )
    assert response.status_code == 202, response.text
    body: dict[str, Any] = response.json()
    return body


def read(client: TestClient, project: dict[str, Any], job: dict[str, Any]) -> dict[str, Any]:
    body: dict[str, Any] = client.get(
        f"/api/projects/{project['id']}/separations/{job['id']}"
    ).json()
    return body


def finish(client: TestClient, project: dict[str, Any]) -> dict[str, Any]:
    job = start(client, project)
    jobs.wait(job["id"], timeout=60)
    return read(client, project, job)


def tracks(client: TestClient, project: dict[str, Any]) -> list[dict[str, Any]]:
    body: list[dict[str, Any]] = client.get(f"{session_url(project)}/tracks").json()
    return body


def wait_until(check: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 20
    while not check():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.02)


def test_makes_two_tracks_that_add_up_to_the_untouched_original(
    client: TestClient, project: dict[str, Any], install: Install
) -> None:
    install(FAKE_WORKER)
    original = Path(project["track"]["file_path"])
    before = original.read_bytes()
    client.patch(
        f"/api/projects/{project['id']}/tracks/{project['track']['id']}",
        json={"gain_db": -3.0, "pan": 0.2, "start_offset_seconds": 1.25},
    )

    job = finish(client, project)

    assert (job["status"], job["progress"], job["error"]) == ("done", 1.0, None)
    source, vocals, instrumental = tracks(client, project)
    assert (vocals["id"], instrumental["id"]) == (
        job["vocals_track_id"],
        job["instrumental_track_id"],
    )
    assert (vocals["name"], vocals["role"]) == ("Vocals (Song)", "vocals")
    assert (instrumental["name"], instrumental["role"]) == ("Instrumental (Song)", "instrumental")
    for stem in (vocals, instrumental):
        assert (stem["gain_db"], stem["pan"], stem["mute"]) == (-3.0, 0.2, False)
        assert stem["start_offset_seconds"] == 1.25
        assert stem["frames"] == source["frames"]
        assert stem["sample_rate"] == 48_000
    # Muted, so the mix does not get louder; the file is as it was.
    assert source["mute"] is True
    assert original.read_bytes() == before

    parts = [sf.read(item["file_path"], dtype="float64")[0] for item in (vocals, instrumental)]
    whole = sf.read(original, dtype="float64")[0]
    assert np.abs(sum(parts) - whole).max() < 1e-6
    # Away from the edges, where resampling to the model's rate and back rings.
    middle = slice(10_000, -10_000)
    np.testing.assert_allclose(parts[0][middle], whole[middle] * 0.4, atol=1e-3)


def test_stems_keep_the_routing_and_automation_of_the_source(
    client: TestClient, project: dict[str, Any], install: Install
) -> None:
    install(FAKE_WORKER)
    track_id = project["track"]["id"]
    group, echo = (
        client.post(f"{session_url(project)}/buses", json={"name": name, "track_ids": ids}).json()
        for name, ids in (("Group", [track_id]), ("Echo", []))
    )
    sends = [{"bus": echo["id"], "level_db": -12.0}]
    url = f"/api/projects/{project['id']}/tracks/{track_id}"
    levels = [{"start_seconds": 0.2, "end_seconds": 0.6, "gain_db": -6.0, "fade_seconds": 0.05}]
    changes = {"sends": sends, "automation": levels}
    assert client.patch(url, json=changes).status_code == 200

    assert finish(client, project)["status"] == "done"

    for stem in tracks(client, project)[1:]:
        assert (stem["output_bus"], stem["sends"]) == (group["id"], sends)
        assert stem["automation"] == levels


def test_is_one_entry_in_the_version_history(
    client: TestClient, project: dict[str, Any], install: Install
) -> None:
    install(FAKE_WORKER)
    finish(client, project)
    revisions = client.get(f"{session_url(project)}/revisions").json()
    items = revisions["items"] if isinstance(revisions, dict) else revisions
    assert len(items) == 2
    assert items[0]["summary"] == "Separated the vocals of Song"

    url = f"{session_url(project)}/revisions/{items[1]['id']}/restore"
    response = client.post(url, json={"expected_revision": items[0]["number"]})
    assert response.status_code == 200, response.text
    (track,) = tracks(client, project)
    assert (track["name"], track["mute"]) == ("Song", False)


def test_mono_stays_mono_at_its_own_sample_rate(
    client: TestClient, tmp_path: Path, install: Install
) -> None:
    install(FAKE_WORKER)
    project = make_project(client, tmp_path, sine(300.0, 1.0, sample_rate=96_000), 96_000)
    assert finish(client, project)["status"] == "done"
    for stem in tracks(client, project)[1:]:
        assert (stem["channels"], stem["sample_rate"], stem["frames"]) == (1, 96_000, 96_000)


def test_cancel_kills_the_worker_and_changes_nothing(
    client: TestClient, project: dict[str, Any], install: Install
) -> None:
    install(WAITING_WORKER)
    job = start(client, project)
    wait_until(lambda: read(client, project, job)["progress"] == 0.25)
    process = separations._processes[job["id"]]
    url = f"/api/projects/{project['id']}/separations/{job['id']}/cancel"
    assert client.post(url).status_code == 200
    jobs.wait(job["id"], timeout=20)

    assert process.poll() is not None
    assert read(client, project, job)["status"] == "cancelled"
    (track,) = tracks(client, project)
    assert track["mute"] is False
    assert client.post(url).status_code == 409


def test_stop_while_writing_the_stems_changes_nothing(
    client: TestClient, project: dict[str, Any], install: Install, monkeypatch: pytest.MonkeyPatch
) -> None:
    install(FAKE_WORKER)
    write = io.write

    def stop_then_write(path: Path, *args: Any, **kwargs: Any) -> None:
        if path.name.endswith("-instrumental.wav"):
            (job_id,) = separations._running
            url = f"/api/projects/{project['id']}/separations/{job_id}/cancel"
            assert client.post(url).status_code == 200
        write(path, *args, **kwargs)

    monkeypatch.setattr(io, "write", stop_then_write)
    assert finish(client, project)["status"] == "cancelled"
    (track,) = tracks(client, project)
    assert track["mute"] is False


def test_stop_is_refused_once_the_tracks_are_being_added(
    client: TestClient, project: dict[str, Any], install: Install, monkeypatch: pytest.MonkeyPatch
) -> None:
    install(FAKE_WORKER)
    import_tracks = track_service.import_tracks
    answers = []

    def stop_then_import(*args: Any, **kwargs: Any) -> Any:
        (job_id,) = separations._running
        url = f"/api/projects/{project['id']}/separations/{job_id}/cancel"
        answers.append(client.post(url).status_code)
        return import_tracks(*args, **kwargs)

    monkeypatch.setattr(track_service, "import_tracks", stop_then_import)
    assert finish(client, project)["status"] == "done"
    assert answers == [409]
    assert len(tracks(client, project)) == 3


def test_live_playback_keeps_stems_that_peak_above_full_scale(
    client: TestClient, project: dict[str, Any], install: Install
) -> None:
    install(FAKE_WORKER.replace("audio * 0.4", "audio * 1.5"))
    finish(client, project)
    vocals = tracks(client, project)[1]
    url = f"/api/projects/{project['id']}/tracks/{vocals['id']}"
    for _ in range(2):  # Made, then served from the cache.
        response = client.get(f"{url}/playback")
        assert response.headers["content-type"] == "audio/wav"
        played = sf.read(BytesIO(response.content), dtype="float32")[0]
        np.testing.assert_array_equal(played, sf.read(vocals["file_path"], dtype="float32")[0])
        assert np.abs(played).max() > 1.4
    folder = Path(project["workspace_path"]) / "previews/playback"
    assert len(list(folder.iterdir())) == 1
    assert client.delete(url).status_code == 204
    assert list(folder.iterdir()) == []


def test_a_track_is_separated_once_at_a_time_and_queued_jobs_can_be_cancelled(
    client: TestClient, project: dict[str, Any], tmp_path: Path, install: Install
) -> None:
    install(WAITING_WORKER)
    first = start(client, project)
    again = client.post(
        f"/api/projects/{project['id']}/tracks/{project['track']['id']}/separations"
    )
    assert again.status_code == 409
    assert again.json()["detail"] == "Song is already being separated"

    other = make_project(client, tmp_path, sine(200.0, 0.5))
    queued = start(client, other)
    assert read(client, other, queued)["status"] == "queued"
    cancelled = client.post(f"/api/projects/{other['id']}/separations/{queued['id']}/cancel")
    assert cancelled.json()["status"] == "cancelled"
    client.post(f"/api/projects/{project['id']}/separations/{first['id']}/cancel")
    jobs.wait(first["id"], timeout=20)


def test_removing_the_track_meanwhile_fails_cleanly(
    client: TestClient, project: dict[str, Any], install: Install, tmp_path: Path
) -> None:
    gate = tmp_path / "gate"
    install(
        "import json, os, time\n"
        'print(json.dumps({"stage": "separating", "progress": 0.25}), flush=True)\n'
        f"while not os.path.exists({str(gate)!r}): time.sleep(0.02)\n" + FAKE_WORKER
    )
    job = start(client, project)
    wait_until(lambda: read(client, project, job)["progress"] == 0.25)
    url = f"/api/projects/{project['id']}/tracks/{project['track']['id']}"
    assert client.delete(url).status_code == 204
    gate.touch()
    jobs.wait(job["id"], timeout=20)
    body = read(client, project, job)
    assert body["status"] == "failed"
    assert body["error"] == "Song was removed before the separation finished"
    assert tracks(client, project) == []


@pytest.mark.parametrize(
    ("code", "message"),
    [
        ("raise SystemExit('the model broke')", "Vocal separation failed: the model broke"),
        ("raise MemoryError('MPS backend out of memory')", "There was not enough memory"),
        ("import os; os.kill(os.getpid(), 9)", "There was not enough memory"),
    ],
)
def test_worker_failures_are_explained(
    client: TestClient, project: dict[str, Any], install: Install, code: str, message: str
) -> None:
    install(code)
    job = finish(client, project)
    assert job["status"] == "failed"
    assert job["error"].startswith(message)
    assert len(tracks(client, project)) == 1


def test_stopping_the_server_stops_the_worker(
    client: TestClient, project: dict[str, Any], install: Install
) -> None:
    install(WAITING_WORKER)
    job = start(client, project)
    wait_until(lambda: job["id"] in separations._processes)
    process: subprocess.Popen[str] = separations._processes[job["id"]]
    separations.shutdown()
    jobs.wait(job["id"], timeout=20)
    assert process.poll() is not None


def test_jobs_of_a_stopped_server_are_marked(
    client: TestClient, project: dict[str, Any], install: Install, monkeypatch: pytest.MonkeyPatch
) -> None:
    install(FAKE_WORKER)
    monkeypatch.setattr(jobs, "submit", lambda *args, **kwargs: None)
    job = start(client, project)
    body = read(client, project, job)
    assert (body["status"], body["error"]) == ("failed", separations.INTERRUPTED)


def test_long_tracks_and_full_disks_are_refused_up_front(
    client: TestClient, project: dict[str, Any], install: Install, monkeypatch: pytest.MonkeyPatch
) -> None:
    install(FAKE_WORKER)
    url = f"/api/projects/{project['id']}/tracks/{project['track']['id']}/separations"
    with monkeypatch.context() as patch:
        patch.setattr(separation, "MAX_SECONDS", 1)
        assert client.post(url).status_code == 422
    monkeypatch.setattr(separations, "DISK_MARGIN_BYTES", 1 << 60)
    response = client.post(url)
    assert response.status_code == 422
    assert response.json()["detail"].startswith("Not enough disk space")


def test_reports_what_is_missing(
    client: TestClient, project: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "separator_venv", tmp_path / "venv")
    support = client.get("/api/audio/separation").json()
    assert (support["available"], support["problem"]) == (
        False,
        "Vocal separation is not installed",
    )
    assert support["model_license"] == "MIT"
    response = client.post(
        f"/api/projects/{project['id']}/tracks/{project['track']['id']}/separations"
    )
    assert response.status_code == 409
    assert separation.setup_command() in response.json()["detail"]

    # The environment alone is not enough, and neither is half a model file.
    python = separation.environment_python()
    python.parent.mkdir(parents=True)
    python.touch()
    folder = tmp_path / "models"
    monkeypatch.setattr(type(settings), "separation_models_dir", property(lambda _: folder))
    folder.mkdir()
    for file in separation.model_info().files:
        (folder / file.name).write_bytes(b"half")
    assert separation.problem() == "The vocal separation model is not downloaded"


def test_a_running_download_is_told_apart_from_an_abandoned_one(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "separator_venv", tmp_path / "venv")
    monkeypatch.setattr(type(settings), "separation_models_dir", property(lambda _: tmp_path))
    python = separation.environment_python()
    python.parent.mkdir(parents=True)
    python.touch()
    partial = tmp_path / f"{separation.model_info().files[0].name}.partial"
    partial.touch()
    support = client.get("/api/audio/separation").json()
    assert (support["available"], support["downloading"]) == (False, True)
    assert support["problem"] == "The vocal separation model is still being downloaded"
    os.utime(partial, (0, 0))
    support = client.get("/api/audio/separation").json()
    assert (support["available"], support["downloading"]) == (False, False)


def test_docker_gets_commands_that_work_there(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def command() -> str:
        return str(client.get("/api/audio/separation").json()["setup_command"])

    monkeypatch.setattr(settings, "separator_venv", tmp_path / "venv")
    assert command() == "python3 scripts/setup_vocals.py"
    monkeypatch.setattr(settings, "compose_command", "docker compose")
    assert command() == "echo WITH_VOCALS=true >> .env && docker compose up --build -d"
    python = separation.environment_python()
    python.parent.mkdir(parents=True)
    python.touch()
    assert command() == "docker compose exec backend python -m separator.download_model"


def test_download_keeps_only_the_expected_file(tmp_path: Path) -> None:
    source = tmp_path / "source.bin"
    source.write_bytes(b"model")
    file: dict[str, object] = {
        "name": "model.bin",
        "url": source.as_uri(),
        "size": 5,
        "sha256": hashlib.sha256(b"model").hexdigest(),
    }
    download_model.download(file, tmp_path / "models")
    assert (tmp_path / "models/model.bin").read_bytes() == b"model"

    partial = tmp_path / "models/model.bin.partial"
    partial.write_bytes(b"mo")
    with pytest.raises(SystemExit, match="already being downloaded"):
        download_model.download(file, tmp_path / "models")
    assert partial.read_bytes() == b"mo"
    partial.unlink()

    with pytest.raises(SystemExit, match="not the expected file"):
        download_model.download({**file, "name": "other.bin", "sha256": "0"}, tmp_path / "models")
    assert [path.name for path in (tmp_path / "models").iterdir()] == ["model.bin"]


def test_other_projects_cannot_see_a_separation(
    client: TestClient, project: dict[str, Any], install: Install
) -> None:
    install(FAKE_WORKER)
    job = finish(client, project)
    other = client.post("/api/projects", json={"name": "Other"}).json()
    assert client.get(f"/api/projects/{other['id']}/separations/{job['id']}").status_code == 404
    assert len(client.get(f"{session_url(project)}/separations").json()) == 1
    assert client.delete(f"/api/projects/{project['id']}").status_code == 204
