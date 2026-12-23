"""Track import, mixer settings, alignment, master bus, waveforms, analysis, and masking."""

import hashlib
import io as stdio
import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from app.core.config import settings
from tests.audio_signals import noise, sine, write_file

FileSpec = tuple[str, bytes]


def audio_bytes(tmp_path: Path, name: str, audio: np.ndarray, sample_rate: int = 48_000) -> bytes:
    return write_file(tmp_path / name, audio, sample_rate=sample_rate).read_bytes()


@pytest.fixture
def project(client: TestClient) -> dict[str, Any]:
    response = client.post("/api/projects", json={"name": "Stems"})
    assert response.status_code == 201
    body: dict[str, Any] = response.json()
    return body


def session_url(project: dict[str, Any]) -> str:
    return f"/api/projects/{project['id']}/sessions/{project['sessions'][0]['id']}"


def upload(
    client: TestClient,
    project: dict[str, Any],
    files: list[FileSpec],
    data: dict[str, Any] | None = None,
) -> Any:
    return client.post(
        f"{session_url(project)}/tracks",
        files=[("files", (name, content)) for name, content in files],
        data=data or {},
    )


def import_stems(
    client: TestClient, project: dict[str, Any], tmp_path: Path, **data: Any
) -> list[dict[str, Any]]:
    files = [
        ("Kick.wav", audio_bytes(tmp_path, "kick.wav", sine(60.0, 2.0, amplitude=0.6))),
        ("Bass Line.flac", audio_bytes(tmp_path, "bass.flac", sine(80.0, 2.0, channels=2))),
    ]
    response = upload(client, project, files, data)
    assert response.status_code == 201, response.text
    tracks: list[dict[str, Any]] = response.json()["tracks"]
    return tracks


def test_sidechain_is_for_tracks_only(client: TestClient, project: dict[str, Any]) -> None:
    session_id = project["sessions"][0]["id"]
    refused = client.put(
        f"/api/projects/{project['id']}/sessions/{session_id}/master",
        json={"effects": [{"type": "sidechain"}]},
    )
    assert refused.status_code == 422


def test_import_multiple_stems(client: TestClient, project: dict[str, Any], tmp_path: Path) -> None:
    kick = audio_bytes(tmp_path, "kick.wav", sine(60.0, 2.0))
    response = upload(
        client,
        project,
        [("Kick.wav", kick), ("Bass Line.flac", audio_bytes(tmp_path, "b.flac", sine(channels=2)))],
        {"start_offsets": ["0", "1.5"], "roles": ["drums", "bass"]},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    kick_track, bass_track = body["tracks"]
    assert kick_track["name"] == "Kick"
    assert kick_track["role"] == "drums"
    assert kick_track["format"] == "wav"
    assert kick_track["channels"] == 1
    assert kick_track["sample_rate"] == 48_000
    assert kick_track["duration_seconds"] == pytest.approx(2.0)
    assert kick_track["bit_depth"] == 24
    assert kick_track["sha256"] == hashlib.sha256(kick).hexdigest()
    assert kick_track["position"] == 0
    assert kick_track["effects"] == []
    assert bass_track["name"] == "Bass Line"
    assert bass_track["start_offset_seconds"] == 1.5
    assert bass_track["position"] == 1
    assert bass_track["channels"] == 2
    # Different lengths are allowed, with a warning about alignment.
    assert any("differ in length" in warning for warning in body["warnings"])

    # The original is stored byte for byte in originals/, under a new unique name.
    stored = Path(kick_track["file_path"])
    assert stored.parent == Path(project["workspace_path"]) / "originals"
    assert stored.read_bytes() == kick
    assert stored.name.endswith("-Kick.wav")
    # A waveform overview is cached, and no temporary upload files remain.
    waveforms = Path(project["workspace_path"]) / "previews" / "waveforms"
    assert {p.name for p in waveforms.iterdir()} == {
        f"{Path(t['file_path']).name}.json" for t in body["tracks"]
    }
    assert not [p for p in stored.parent.iterdir() if p.name.startswith(".")]

    listed = client.get(f"{session_url(project)}/tracks").json()
    assert [t["name"] for t in listed] == ["Kick", "Bass Line"]
    metadata = json.loads((Path(project["workspace_path"]) / "session/project.json").read_text())
    assert [t["name"] for t in metadata["sessions"][0]["tracks"]] == ["Kick", "Bass Line"]


@pytest.mark.parametrize("extension", ["mp3", "aiff"])
def test_import_mp3_and_aiff(
    client: TestClient, project: dict[str, Any], tmp_path: Path, extension: str
) -> None:
    content = audio_bytes(tmp_path, f"a.{extension}", sine(440.0, 1.0, sample_rate=44_100), 44_100)
    response = upload(client, project, [(f"Vox.{extension}", content)])
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["tracks"][0]["format"] == extension
    assert any("44100 Hz" in warning for warning in body["warnings"])
    if extension == "mp3":
        assert any("lossy" in warning for warning in body["warnings"])


def test_bad_file_rejects_the_whole_import(
    client: TestClient, project: dict[str, Any], tmp_path: Path
) -> None:
    good = audio_bytes(tmp_path, "good.wav", sine())
    response = upload(client, project, [("good.wav", good), ("bad.wav", b"not audio" * 100)])
    assert response.status_code == 422
    assert "bad.wav" in response.json()["detail"]
    originals = Path(project["workspace_path"]) / "originals"
    assert list(originals.iterdir()) == []
    assert client.get(f"{session_url(project)}/tracks").json() == []


@pytest.mark.parametrize(
    ("files", "data", "message"),
    [
        ([("notes.txt", b"hello")], {}, "Unsupported file type"),
        ([("a.wav", b"")], {"start_offsets": ["1", "2"]}, "one start offset per file"),
        ([("a.wav", b"")], {"roles": ["a", "b"]}, "one role per file"),
        ([("a.wav", b"")], {"start_offsets": ["99999"]}, "within an hour"),
    ],
)
def test_import_validation(
    client: TestClient,
    project: dict[str, Any],
    files: list[FileSpec],
    data: dict[str, Any],
    message: str,
) -> None:
    response = upload(client, project, files, data)
    assert response.status_code == 422
    assert message in response.json()["detail"]


def test_import_rejects_unsupported_sample_rate(
    client: TestClient, project: dict[str, Any], tmp_path: Path
) -> None:
    content = audio_bytes(tmp_path, "low.wav", sine(100.0, 0.5, sample_rate=4000), 4000)
    response = upload(client, project, [("low.wav", content)])
    assert response.status_code == 422
    assert "4000 Hz" in response.json()["detail"]


def test_import_rejects_files_over_the_size_limit(
    client: TestClient, project: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "max_upload_mb", 1)
    content = audio_bytes(tmp_path, "big.wav", noise(10.0))
    response = upload(client, project, [("big.wav", content)])
    assert response.status_code == 413
    assert list((Path(project["workspace_path"]) / "originals").iterdir()) == []


def test_file_names_cannot_escape_originals(
    client: TestClient, project: dict[str, Any], tmp_path: Path
) -> None:
    content = audio_bytes(tmp_path, "a.wav", sine())
    response = upload(client, project, [("../../../etc/evil name!.wav", content)])
    assert response.status_code == 201, response.text
    track = response.json()["tracks"][0]
    assert Path(track["file_path"]).parent == Path(project["workspace_path"]) / "originals"
    assert track["stored_filename"].endswith("-evil name.wav")
    assert track["source_filename"] == "evil name!.wav"


def test_unknown_project_session_and_track(
    client: TestClient, project: dict[str, Any], tmp_path: Path
) -> None:
    assert client.get("/api/projects/nope/sessions/1/tracks").json() == {
        "detail": "Project not found"
    }
    response = client.get(f"/api/projects/{project['id']}/sessions/999/tracks")
    assert response.status_code == 404
    assert response.json() == {"detail": "Session not found"}
    assert client.get(f"/api/projects/{project['id']}/tracks/999").status_code == 404
    # A track is only reachable through its own project.
    track = import_stems(client, project, tmp_path)[0]
    other = client.post("/api/projects", json={"name": "Other"}).json()
    assert client.get(f"/api/projects/{other['id']}/tracks/{track['id']}").status_code == 404


def test_update_mixer_settings_and_effect_chain(
    client: TestClient, project: dict[str, Any], tmp_path: Path
) -> None:
    track = import_stems(client, project, tmp_path)[0]
    url = f"/api/projects/{project['id']}/tracks/{track['id']}"
    chain = [
        {"type": "highpass", "frequency_hz": 30},
        {"type": "compressor", "threshold_db": -24, "ratio": 4},
        {"type": "eq", "bands": [{"kind": "peak", "frequency_hz": 60, "gain_db": 2, "q": 1}]},
    ]
    response = client.patch(
        url,
        json={
            "name": "Kick In",
            "gain_db": -3.5,
            "pan": -0.2,
            "mute": True,
            "solo": True,
            "start_offset_seconds": 0.75,
            "effects": chain,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["name"] == "Kick In"
    assert body["gain_db"] == -3.5
    assert body["pan"] == -0.2
    assert body["mute"] is True and body["solo"] is True
    assert body["start_offset_seconds"] == 0.75
    assert [effect["type"] for effect in body["effects"]] == ["highpass", "compressor", "eq"]
    assert body["effects"][1]["attack_ms"] == 10.0
    # The original file is untouched by any setting.
    assert hashlib.sha256(Path(body["file_path"]).read_bytes()).hexdigest() == track["sha256"]
    assert client.get(url).json()["effects"] == body["effects"]


@pytest.mark.parametrize(
    "payload",
    [
        {"pan": 2},
        {"gain_db": 50},
        {"effects": [{"type": "warp-drive"}]},
        {"effects": [{"type": "eq", "bands": [{"gain_db": 99}]}]},
        {"name": None},
        {"effects": None},
        {"wat": 1},
    ],
)
def test_invalid_track_updates(
    client: TestClient, project: dict[str, Any], tmp_path: Path, payload: dict[str, Any]
) -> None:
    track = import_stems(client, project, tmp_path)[0]
    response = client.patch(f"/api/projects/{project['id']}/tracks/{track['id']}", json=payload)
    assert response.status_code == 422
    assert "detail" in response.json()


def test_alignment_moves_several_tracks(
    client: TestClient, project: dict[str, Any], tmp_path: Path
) -> None:
    kick, bass = import_stems(client, project, tmp_path)
    response = client.put(
        f"{session_url(project)}/alignment",
        json={
            "offsets": [
                {"track_id": kick["id"], "start_offset_seconds": 0.5},
                {"track_id": bass["id"], "start_offset_seconds": -0.25},
            ]
        },
    )
    assert response.status_code == 200, response.text
    assert [t["start_offset_seconds"] for t in response.json()] == [0.5, -0.25]
    response = client.put(
        f"{session_url(project)}/alignment",
        json={"offsets": [{"track_id": 9999, "start_offset_seconds": 0}]},
    )
    assert response.status_code == 404


def test_master_bus(client: TestClient, project: dict[str, Any]) -> None:
    url = f"{session_url(project)}/master"
    assert client.get(url).json() == {"gain_db": 0.0, "effects": []}
    chain = [{"type": "eq", "bands": []}, {"type": "limiter", "ceiling_db": -1}]
    response = client.put(url, json={"gain_db": 2.0, "effects": chain})
    assert response.status_code == 200, response.text
    assert response.json()["effects"][1]["true_peak"] is True
    assert client.get(url).json()["gain_db"] == 2.0
    metadata = json.loads((Path(project["workspace_path"]) / "session/project.json").read_text())
    assert metadata["sessions"][0]["master"]["effects"][1]["type"] == "limiter"
    bad = client.put(url, json={"effects": [{"type": "limiter", "ceiling_db": 3}]})
    assert bad.status_code == 422


def test_delete_track_moves_original_to_trash(
    client: TestClient, project: dict[str, Any], tmp_path: Path
) -> None:
    track = import_stems(client, project, tmp_path)[0]
    original = Path(track["file_path"])
    response = client.delete(f"/api/projects/{project['id']}/tracks/{track['id']}")
    assert response.status_code == 204
    assert not original.exists()
    trashed = list((settings.data_dir / "trash").glob(f"{project['id']}-track-{track['id']}-*"))
    assert len(trashed) == 1
    assert (trashed[0] / original.name).exists()
    assert [t["name"] for t in client.get(f"{session_url(project)}/tracks").json()] == ["Bass Line"]


def test_download_original(client: TestClient, project: dict[str, Any], tmp_path: Path) -> None:
    track = import_stems(client, project, tmp_path)[0]
    response = client.get(f"/api/projects/{project['id']}/tracks/{track['id']}/file")
    assert response.status_code == 200
    assert hashlib.sha256(response.content).hexdigest() == track["sha256"]


def test_playback_copy_is_stereo_flac_and_cached(
    client: TestClient, project: dict[str, Any], tmp_path: Path
) -> None:
    content = audio_bytes(tmp_path, "s.aiff", noise(0.5, channels=6), 44_100)
    track = upload(client, project, [("Surround.aiff", content)]).json()["tracks"][0]
    url = f"/api/projects/{project['id']}/tracks/{track['id']}/playback"
    response = client.get(url)
    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/flac"
    info = sf.info(stdio.BytesIO(response.content))
    assert (info.format, info.channels, info.samplerate) == ("FLAC", 2, 44_100)
    cached = Path(project["workspace_path"]) / "previews/playback"
    assert len(list(cached.iterdir())) == 1
    assert client.get(url).content == response.content
    # The original is untouched, and the cache goes away with the track.
    assert hashlib.sha256(Path(track["file_path"]).read_bytes()).hexdigest() == track["sha256"]
    client.delete(f"/api/projects/{project['id']}/tracks/{track['id']}")
    assert list(cached.iterdir()) == []


def test_waveform(client: TestClient, project: dict[str, Any], tmp_path: Path) -> None:
    track = import_stems(client, project, tmp_path)[0]
    url = f"/api/projects/{project['id']}/tracks/{track['id']}/waveform"
    body = client.get(url, params={"buckets": 200}).json()
    assert body["buckets"] == 200
    assert body["channels"] == 1
    assert max(body["max"][0]) == pytest.approx(0.6, abs=0.01)
    # Regenerated when the cache file has gone missing.
    cache = Path(project["workspace_path"]) / "previews/waveforms"
    for file in cache.iterdir():
        file.unlink()
    assert client.get(url, params={"buckets": 50}).json()["buckets"] == 50
    assert client.get(url, params={"buckets": 0}).status_code == 422


def test_analysis_is_cached_and_can_be_refreshed(
    client: TestClient, project: dict[str, Any], tmp_path: Path
) -> None:
    track = import_stems(client, project, tmp_path)[0]
    url = f"/api/projects/{project['id']}/tracks/{track['id']}/analysis"
    report = client.get(url).json()
    assert report["loudness"]["integrated_lufs"] < 0
    assert report["levels"]["sample_peak_dbfs"] == pytest.approx(-4.44, abs=0.05)
    assert report["stereo"]["is_mono"] is True
    assert not report["clipping"]["has_clipping"]
    assert client.get(f"/api/projects/{project['id']}/tracks/{track['id']}").json()["analyzed"]
    assert client.get(url).json() == report
    assert client.get(url, params={"refresh": True}).json()["levels"] == report["levels"]

    client.patch(
        f"/api/projects/{project['id']}/tracks/{track['id']}",
        json={"gain_db": -6.0, "pan": -1.0},
    )
    processed = client.get(url, params={"processed": True}).json()
    assert processed["channels"] == 2
    assert processed["levels"]["sample_peak_dbfs"] == pytest.approx(-4.44 - 6.0, abs=0.05)
    assert processed["levels"]["channels"][1]["sample_peak_dbfs"] < -100


def test_masking_between_session_tracks(
    client: TestClient, project: dict[str, Any], tmp_path: Path
) -> None:
    files = [
        ("Kick.wav", audio_bytes(tmp_path, "k.wav", sine(100.0, 3.0, amplitude=0.5))),
        ("Bass.wav", audio_bytes(tmp_path, "b.wav", sine(100.0, 3.0, amplitude=0.4))),
        ("Hats.wav", audio_bytes(tmp_path, "h.wav", sine(9000.0, 3.0, amplitude=0.3))),
    ]
    tracks = upload(client, project, files).json()["tracks"]
    report = client.get(f"{session_url(project)}/masking").json()
    assert len(report["pairs"]) == 1
    assert {report["pairs"][0]["name_a"], report["pairs"][0]["name_b"]} == {"Kick", "Bass"}
    # Muted tracks are left out.
    client.patch(f"/api/projects/{project['id']}/tracks/{tracks[1]['id']}", json={"mute": True})
    assert client.get(f"{session_url(project)}/masking").json()["pairs"] == []
    assert (
        client.get(f"{session_url(project)}/masking", params={"processed": False}).json()["pairs"]
        == []
    )


def test_capabilities(client: TestClient) -> None:
    body = client.get("/api/audio/capabilities").json()
    assert {".wav", ".flac", ".mp3", ".aiff", ".aif"} <= set(body["import_extensions"])
    assert body["export_formats"] == ["wav", "flac", "aiff"]
    assert "limiter" in body["effects"] and "reverb" in body["effects"]
    assert isinstance(body["ffmpeg_available"], bool)


def test_import_streams_without_a_filename_extension_fail_cleanly(
    client: TestClient, project: dict[str, Any]
) -> None:
    response = client.post(
        f"{session_url(project)}/tracks", files=[("files", ("noext", stdio.BytesIO(b"x")))]
    )
    assert response.status_code == 422
