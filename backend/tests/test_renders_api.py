"""Background renders: queueing, files on disk, analysis, determinism, and failures."""

import hashlib
import threading
from pathlib import Path
from typing import Any

import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from app.services import jobs, renders
from tests.audio_signals import noise, sine, write_file


@pytest.fixture
def project(client: TestClient, tmp_path: Path) -> dict[str, Any]:
    body: dict[str, Any] = client.post("/api/projects", json={"name": "Night Song"}).json()
    url = f"/api/projects/{body['id']}/sessions/{body['sessions'][0]['id']}/tracks"
    files = [
        (
            "files",
            ("Drums.wav", write_file(tmp_path / "d.wav", noise(2.0, amplitude=0.2)).read_bytes()),
        ),
        (
            "files",
            (
                "Keys.flac",
                write_file(
                    tmp_path / "k.flac",
                    sine(330.0, 1.5, channels=2, sample_rate=44_100),
                    sample_rate=44_100,
                ).read_bytes(),
            ),
        ),
    ]
    response = client.post(url, files=files, data={"start_offsets": ["0", "0.5"]})
    assert response.status_code == 201, response.text
    body["tracks"] = response.json()["tracks"]
    return body


def session_url(project: dict[str, Any]) -> str:
    return f"/api/projects/{project['id']}/sessions/{project['sessions'][0]['id']}"


def render(client: TestClient, project: dict[str, Any], **options: Any) -> dict[str, Any]:
    response = client.post(f"{session_url(project)}/renders", json=options)
    assert response.status_code == 202, response.text
    queued: dict[str, Any] = response.json()
    assert queued["status"] in ("queued", "running", "done")
    jobs.wait(queued["id"], timeout=60)
    body: dict[str, Any] = client.get(
        f"/api/projects/{project['id']}/renders/{queued['id']}"
    ).json()
    return body


def test_export_render_writes_a_file_with_analysis(
    client: TestClient, project: dict[str, Any]
) -> None:
    client.put(
        f"{session_url(project)}/master",
        json={"effects": [{"type": "limiter", "ceiling_db": -1.0}]},
    )
    body = render(client, project, tail_seconds=0.5)
    assert body["status"] == "done", body["error"]
    assert body["format"] == "wav"
    assert body["sample_rate"] == 48_000
    assert body["bit_depth"] == 24
    path = Path(body["file_path"])
    assert path.parent == Path(project["workspace_path"]) / "exports"
    assert path.name.startswith("Main-mix-export-")
    info = sf.info(str(path))
    assert info.samplerate == 48_000
    assert info.channels == 2
    assert info.subtype == "PCM_24"
    # The Keys stem starts at 0.5 s and lasts 1.5 s, then the 0.5 s tail.
    assert info.duration == pytest.approx(2.5, abs=0.01)
    assert body["analysis"]["levels"]["true_peak_dbtp"] <= -0.9
    assert body["analysis"]["loudness"]["integrated_lufs"] is not None
    assert body["started_at"] and body["finished_at"]

    download = client.get(f"/api/projects/{project['id']}/renders/{body['id']}/file")
    assert download.status_code == 200
    assert download.content == path.read_bytes()


def test_preview_window_goes_to_previews(client: TestClient, project: dict[str, Any]) -> None:
    body = render(
        client,
        project,
        kind="preview",
        format="flac",
        bit_depth=16,
        sample_rate=44100,
        channels=1,
        start_seconds=0.5,
        duration_seconds=1.0,
    )
    assert body["status"] == "done", body["error"]
    path = Path(body["file_path"])
    assert path.parent == Path(project["workspace_path"]) / "previews"
    assert path.suffix == ".flac"
    info = sf.info(str(path))
    assert (info.samplerate, info.channels, info.subtype) == (44_100, 1, "PCM_16")
    assert info.duration == pytest.approx(1.0, abs=0.001)


def test_renders_are_deterministic_and_originals_untouched(
    client: TestClient, project: dict[str, Any]
) -> None:
    originals = {t["id"]: Path(t["file_path"]).read_bytes() for t in project["tracks"]}
    client.patch(
        f"/api/projects/{project['id']}/tracks/{project['tracks'][0]['id']}",
        json={"effects": [{"type": "compressor"}, {"type": "reverb"}], "pan": 0.3},
    )
    first = render(client, project, bit_depth=16)
    second = render(client, project, bit_depth=16)
    assert first["status"] == second["status"] == "done"
    digest = [
        hashlib.sha256(Path(r["file_path"]).read_bytes()).hexdigest() for r in (first, second)
    ]
    assert digest[0] == digest[1]
    for track in project["tracks"]:
        assert Path(track["file_path"]).read_bytes() == originals[track["id"]]


def test_render_uses_a_snapshot_of_the_session(client: TestClient, project: dict[str, Any]) -> None:
    body = render(client, project)
    stored = body["id"]
    track_id = project["tracks"][0]["id"]
    client.patch(f"/api/projects/{project['id']}/tracks/{track_id}", json={"gain_db": -20})
    # The finished render keeps the settings it was made with.
    from app.models import Render
    from tests.conftest import TestingSession

    with TestingSession() as db:
        row = db.get(Render, stored)
        assert row is not None
        assert row.mix["tracks"][0]["gain_db"] == 0.0


def test_project_defaults_choose_the_export_format(
    client: TestClient, project: dict[str, Any]
) -> None:
    client.patch(f"/api/projects/{project['id']}/settings", json={"export_format": "flac"})
    body = render(client, project)
    assert body["format"] == "flac"
    assert Path(body["file_path"]).suffix == ".flac"


def test_list_and_delete_renders(client: TestClient, project: dict[str, Any]) -> None:
    first = render(client, project)
    second = render(client, project, kind="preview", duration_seconds=0.5)
    listed = client.get(f"{session_url(project)}/renders").json()
    assert [r["id"] for r in listed] == [second["id"], first["id"]]
    response = client.delete(f"/api/projects/{project['id']}/renders/{first['id']}")
    assert response.status_code == 204
    assert not Path(first["file_path"]).exists()
    assert client.get(f"/api/projects/{project['id']}/renders/{first['id']}").status_code == 404


def test_failed_render_reports_the_error(client: TestClient, project: dict[str, Any]) -> None:
    for track in project["tracks"]:
        client.patch(f"/api/projects/{project['id']}/tracks/{track['id']}", json={"mute": True})
    body = render(client, project)
    assert body["status"] == "failed"
    assert "Nothing to render" in body["error"]
    assert body["file_path"] is None
    response = client.get(f"/api/projects/{project['id']}/renders/{body['id']}/file")
    assert response.status_code == 409
    assert list((Path(project["workspace_path"]) / "exports").iterdir()) == []


def test_render_runs_off_the_request_thread(
    client: TestClient, project: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    release = threading.Event()
    seen: list[str] = []
    real = renders.run_render

    def gated(render_id: str) -> None:
        seen.append(threading.current_thread().name)
        release.wait(timeout=30)
        real(render_id)

    monkeypatch.setattr(renders, "run_render", gated)
    response = client.post(f"{session_url(project)}/renders", json={})
    # The request returned while the render was still blocked in the worker.
    assert response.status_code == 202
    render_id = response.json()["id"]
    assert jobs.is_active(render_id)
    in_flight = client.get(f"/api/projects/{project['id']}/renders/{render_id}").json()
    assert in_flight["status"] in ("queued", "running")
    assert client.delete(f"/api/projects/{project['id']}/renders/{render_id}").status_code == 409
    release.set()
    jobs.wait(render_id, timeout=60)
    assert seen and seen[0].startswith("mixsmith-audio")
    done = client.get(f"/api/projects/{project['id']}/renders/{render_id}").json()
    assert done["status"] == "done"


def test_renders_left_behind_by_a_previous_server_are_marked_failed(
    client: TestClient, project: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Pretend the worker never picked the job up, as after a crash or restart.
    monkeypatch.setattr(jobs, "submit", lambda *args: None)
    queued = client.post(f"{session_url(project)}/renders", json={}).json()
    assert queued["status"] == "queued"
    body = client.get(f"/api/projects/{project['id']}/renders/{queued['id']}").json()
    assert body["status"] == "failed"
    assert body["error"] == renders.INTERRUPTED


@pytest.mark.parametrize(
    "payload",
    [
        {"kind": "stem"},
        {"format": "mp3"},
        {"sample_rate": 12345},
        {"channels": 6},
        {"duration_seconds": 0},
        {"tail_seconds": 99},
    ],
)
def test_invalid_render_options(
    client: TestClient, project: dict[str, Any], payload: dict[str, Any]
) -> None:
    response = client.post(f"{session_url(project)}/renders", json=payload)
    assert response.status_code == 422


def test_unknown_render(client: TestClient, project: dict[str, Any]) -> None:
    response = client.get(f"/api/projects/{project['id']}/renders/nope")
    assert response.status_code == 404
    assert response.json() == {"detail": "Render not found"}


def test_renders_owned_by_another_live_process_are_not_interrupted(
    client: TestClient, project: dict[str, Any]
) -> None:
    """The MCP server renders in its own process; the API must not mark those as failed."""
    import os
    import subprocess
    import sys

    from tests.conftest import TestingSession

    done = render(client, project, duration_seconds=0.5)
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        with TestingSession() as db:
            row = db.get(renders.Render, done["id"])
            assert row is not None
            row.status, row.worker_pid = "running", child.pid
            db.commit()
        url = f"/api/projects/{project['id']}/renders/{done['id']}"
        assert client.get(url).json()["status"] == "running"
    finally:
        child.kill()
        child.wait()
    # Once the owner has exited, the render is reported as interrupted.
    body = client.get(url).json()
    assert body["status"] == "failed"
    assert body["error"] == renders.INTERRUPTED
    assert os.getpid() != child.pid
