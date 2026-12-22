"""Importing mixes, stems, and DAW projects: inspection, sound, safety, and rollback."""

import hashlib
import io
import os
import struct
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from app.agents.context import load_facts
from app.audio.types import AudioBuffer
from app.core.config import settings
from app.importers import safe
from app.importers.model import ProjectImportError
from app.importers.units import TempoMap, TempoPoint
from app.services import imports, jobs
from tests.audio_signals import noise, silence, sine
from tests.conftest import TestingSession
from tests.project_files import (
    ableton,
    ableton_clip,
    ableton_track,
    archive,
    dawproject,
    dawproject_track,
    reaper,
    reaper_item,
    reaper_track,
    wav,
)

SR = 48_000


def post(client: TestClient, files: Mapping[str, bytes], url: str = "/api/imports") -> Any:
    return client.post(
        url,
        files=[("files", (Path(name).name, data)) for name, data in files.items()],
        data={"paths": list(files)},
    )


def inspect(client: TestClient, files: Mapping[str, bytes]) -> dict[str, Any]:
    response = post(client, files)
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def commit(client: TestClient, import_id: str, **options: Any) -> dict[str, Any]:
    response = client.post(f"/api/imports/{import_id}/commit", json={"name": "Song", **options})
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def session_of(client: TestClient, result: dict[str, Any]) -> dict[str, Any]:
    project = client.get(f"/api/projects/{result['project_id']}").json()
    base = f"/api/projects/{result['project_id']}/sessions/{result['session_id']}"
    return {
        **project["sessions"][0],
        "tracks": client.get(f"{base}/tracks").json(),
        "master": client.get(f"{base}/master").json(),
    }


def originals(result: dict[str, Any]) -> list[Path]:
    return sorted((settings.projects_dir / result["project_id"] / "originals").iterdir())


def mix(client: TestClient, result: dict[str, Any]) -> AudioBuffer:
    """Render the imported session, and return the audio."""
    base = f"/api/projects/{result['project_id']}"
    queued = client.post(
        f"{base}/sessions/{result['session_id']}/renders", json={"format": "wav", "bit_depth": 32}
    ).json()
    jobs.wait(queued["id"], timeout=60)
    data = client.get(f"{base}/renders/{queued['id']}/file")
    assert data.status_code == 200, data.text
    audio, _ = sf.read(io.BytesIO(data.content), dtype="float32", always_2d=True)
    return np.asarray(audio.T, dtype=np.float32)


def messages(body: dict[str, Any], level: str) -> str:
    return "\n".join(f["message"] for f in body["findings"] if f["level"] == level)


def assert_nothing_staged() -> None:
    root = imports.imports_root()
    assert not root.is_dir() or not list(root.iterdir())


# Audio files


def test_a_stereo_mix_becomes_one_untouched_track(client: TestClient) -> None:
    data = wav(noise(1.0, channels=2))
    body = inspect(client, {"My Song.wav": data})
    assert body["kind"] == "mix"
    assert body["suggested_name"] == "My Song"
    assert body["ready"] is True
    assert client.get("/api/projects").json()["items"] == []

    result = commit(client, body["id"])
    session = session_of(client, result)
    assert [track["name"] for track in session["tracks"]] == ["My Song"]
    assert session["tracks"][0]["gain_db"] == 0
    assert originals(result)[0].read_bytes() == data
    assert_nothing_staged()


def test_stems_in_a_zip_keep_their_sample_rate(client: TestClient) -> None:
    files = {
        "Night/Drums.wav": wav(noise(0.5, sample_rate=44_100), 44_100),
        "Night/Bass.wav": wav(sine(80, 0.5, sample_rate=44_100), 44_100),
        "__MACOSX/Night/._Drums.wav": b"junk",
        "Night/notes.txt": b"hello",
    }
    body = inspect(client, {"Night.zip": archive(files)})
    assert body["kind"] == "stems"
    assert body["suggested_name"] == "Night"
    assert body["sample_rate"] == 44_100
    assert [track["name"] for track in body["tracks"]] == ["Bass", "Drums"]
    session = session_of(client, commit(client, body["id"]))
    assert session["sample_rate"] == 44_100


def _broadcast(audio: AudioBuffer, reference: int) -> bytes:
    data = bytearray(wav(audio))
    chunk = bytes(338) + struct.pack("<Q", reference) + bytes(256)
    data[12:12] = b"bext" + struct.pack("<I", len(chunk)) + chunk
    data[4:8] = struct.pack("<I", len(data) - 8)
    return bytes(data)


def test_stems_with_time_stamps_are_aligned(client: TestClient) -> None:
    hour = 3600 * SR
    body = inspect(
        client,
        {
            "Drums.wav": _broadcast(noise(1.0), hour),
            "Vocal.wav": _broadcast(sine(440, 0.5), hour + SR // 2),
        },
    )
    assert [track["start_offset_seconds"] for track in body["tracks"]] == [0.0, 0.5]
    # Without a stamp on every stem nothing is assumed.
    body = inspect(
        client,
        {"Drums.wav": _broadcast(noise(1.0), hour), "Vocal.wav": wav(sine(440, 0.5))},
    )
    assert [track["start_offset_seconds"] for track in body["tracks"]] == [0.0, 0.0]


# REAPER


def test_reaper_mix_matches_the_source(client: TestClient) -> None:
    """The rendered import is the sum REAPER would make of the same clips."""
    drums, bass, keys = (
        noise(2.0, channels=2, seed=1),
        noise(1.0, seed=2),
        noise(1.5, channels=2, seed=3),
    )
    project = reaper(
        reaper_track("Drums", reaper_item("Media/drums.wav", length=2.0), volume=0.5),
        reaper_track(
            "Bass",
            reaper_item("Media/bass.wav", position=0.25, length=0.5, offset=0.1, gain=0.5)
            + reaper_item("Media/bass.wav", position=1.0, length=0.25, offset=0.6),
        ),
        reaper_track("Keys", reaper_item("Media/keys.wav", position=0.5, length=1.5), pan=1.0),
    )
    files = {
        "Song/Song.rpp": project,
        "Song/Media/drums.wav": wav(drums),
        "Song/Media/bass.wav": wav(bass),
        "Song/Media/keys.wav": wav(keys),
    }
    body = inspect(client, files)
    assert (body["kind"], body["format"], body["version"]) == (
        "project",
        "reaper",
        "7.16/linux-x86_64",
    )
    assert (body["tempo"], body["time_signature"]) == (96, "3/4")
    assert [(t["name"], t["rendered"], t["clips"]) for t in body["tracks"]] == [
        ("Drums", False, 1),
        ("Bass", True, 2),
        ("Keys", False, 1),
    ]
    result = commit(client, body["id"])

    expected = np.zeros((2, 2 * SR), dtype=np.float64)
    expected += drums * 0.5
    expected[:, 12_000:36_000] += bass[:, 4_800:28_800] * 0.5
    expected[:, 48_000:60_000] += bass[:, 28_800:40_800]
    # A stereo track turned fully to the right keeps only its right side.
    expected[1, 24_000:96_000] += keys[1]
    actual = mix(client, result)
    assert actual.shape == expected.shape
    difference = 20 * np.log10(np.max(np.abs(actual - expected)) + 1e-12)
    assert difference < -80

    # Original recordings are kept bit for bit when the whole file is used.
    hashes = {hashlib.sha256(path.read_bytes()).hexdigest() for path in originals(result)}
    assert hashlib.sha256(files["Song/Media/drums.wav"]).hexdigest() in hashes


def test_reaper_folders_effects_and_routing_are_reported(client: TestClient) -> None:
    effects = """<FXCHAIN
      BYPASS 0 0 0
      <VST "VST3: Pro-Q 3 (FabFilter)" "Pro-Q 3.vst3" 0 ""
        aGVsbG8=
      >
      BYPASS 1 0 0
      <JS "loser/3BandEQ" ""
        0 0
      >
    >
    <VOLENV2
      ACT 1 -1
      PT 0 1 0
    >
    AUXRECV 0 0 1 0 0 0 0 0 0 -1:U 0 -1 ''
    """
    midi = "<ITEM\n POSITION 0\n LENGTH 1\n <SOURCE MIDI\n HASDATA 1 960 QN\n >\n >"
    project = reaper(
        reaper_track("Band", folder="1 1", volume=0.5, mute=1),
        reaper_track("Guitar", reaper_item("g.wav"), folder="2 -1", extra=effects),
        reaper_track("Synth", midi),
        reaper_track("Voice", reaper_item("g.wav")),
    )
    body = inspect(client, {"song.RPP": project, "g.wav": wav(noise(1.0))})
    guitar, voice = body["tracks"]
    assert (guitar["group"], guitar["mute"], voice["mute"]) == ("Band", True, False)
    assert guitar["gain_db"] == pytest.approx(-6.02, abs=0.01)
    assert [(p["name"], p["format"], p["enabled"]) for p in guitar["plugins"]] == [
        ("Pro-Q 3 (FabFilter)", "VST3", True),
        ("loser/3BandEQ", "JS", False),
    ]
    lost = messages(body, "lost")
    for text in ("Pro-Q 3", "Automation is not carried over: volume", "from Band", "stem"):
        assert text in lost

    result = commit(client, body["id"])
    report = client.get(
        f"/api/projects/{result['project_id']}/sessions/{result['session_id']}/import-report"
    ).json()
    assert report["plugins"]["Guitar"][0]["name"] == "Pro-Q 3 (FabFilter)"
    kept = settings.projects_dir / result["project_id"] / "session" / "import"
    assert (kept / "source.rpp").read_bytes() == project
    assert (kept / "report.json").is_file()


def test_reaper_loops_fades_and_stretch(client: TestClient) -> None:
    tone = sine(1000, 0.5)
    project = reaper(
        reaper_track("Loop", reaper_item("a.wav", length=1.75, offset=0.25, loop=1)),
        reaper_track("Fade", reaper_item("a.wav", length=0.5, fade=0.1)),
        reaper_track("Slow", reaper_item("a.wav", length=1.0, rate=0.5)),
    )
    body = inspect(client, {"s.rpp": project, "a.wav": wav(tone)})
    assert "stretched" in messages(body, "changed")
    result = commit(client, body["id"])
    stems = {path.name.split("-", 1)[1]: sf.read(path)[0] for path in originals(result)}
    loop = stems["Loop.wav"]
    assert len(loop) == round(1.75 * SR)
    whole = tone[0]
    expected = np.concatenate([whole[12_000:], whole, whole, whole])[: len(loop)]
    assert np.allclose(loop, expected, atol=1e-6)
    fade = stems["Fade.wav"]
    assert fade[0] == 0
    assert np.max(np.abs(fade[:480])) < 0.06
    # Half speed at the same pitch: twice as long, still 1 kHz.
    slow = stems["Slow.wav"]
    assert len(slow) == SR
    middle = slow[12_000:36_000] * np.hanning(24_000)
    peak = np.argmax(np.abs(np.fft.rfft(middle))) * SR / 24_000
    assert peak == pytest.approx(1000, abs=10)


# DAWproject


def test_dawproject_places_clips_and_maps_the_equalizer(client: TestClient) -> None:
    equalizer = """
        <Devices>
          <Equalizer deviceName="EQ-5" deviceRole="audioFX">
            <Enabled value="true"/>
            <Band type="highPass" order="4"><Freq unit="hertz" value="80"/></Band>
            <Band type="bell"><Freq unit="hertz" value="2000"/>
              <Gain unit="decibel" value="-3"/><Q unit="linear" value="1.5"/></Band>
          </Equalizer>
          <Vst3Plugin deviceName="Pro-L 2" deviceRole="audioFX"/>
        </Devices>"""
    lanes = """
      <Lanes track="Drums"><Clips>
        <Clip time="2.0" duration="4.0" contentTimeUnit="seconds" playStart="0.5"
              fadeTimeUnit="beats" fadeInTime="0" fadeOutTime="0">
          <Audio channels="2" duration="4.0" sampleRate="48000">
            <File path="audio/drums.wav"/></Audio>
        </Clip>
      </Clips></Lanes>
      <Lanes track="Keys"><Clips>
        <Clip time="0" duration="8" loopStart="0" loopEnd="2">
          <Warps contentTimeUnit="seconds" timeUnit="beats">
            <Audio channels="1" duration="1.0" sampleRate="48000">
              <File path="audio/keys.wav"/></Audio>
            <Warp time="0" contentTime="0"/><Warp time="2" contentTime="1.0"/>
          </Warps>
        </Clip>
      </Clips></Lanes>"""
    drums, keys = noise(4.0, channels=2), sine(440, 1.0)
    data = dawproject(
        dawproject_track("Drums", channel=equalizer, volume=0.5)
        + dawproject_track("Keys", pan=0.0),
        lanes,
        {"audio/drums.wav": wav(drums), "audio/keys.wav": wav(keys)},
    )
    body = inspect(client, {"Song.dawproject": data})
    assert body["application"] == "Bitwig Studio"
    assert body["missing"] == []
    first, second = body["tracks"]
    # Four beats at 120 bpm are two seconds, one second into the song.
    assert (first["start_offset_seconds"], first["duration_seconds"]) == (1.0, 2.0)
    # The loop lasts two beats, so four rounds fill eight beats.
    assert (second["clips"], second["duration_seconds"], second["pan"]) == (4, 4.0, -1.0)
    assert "EQ-5" in messages(body, "changed")
    assert "Pro-L 2" in messages(body, "lost")
    result = commit(client, body["id"])
    tracks = session_of(client, result)["tracks"]
    assert [effect["type"] for effect in tracks[0]["effects"]] == ["highpass", "eq"]
    stem = next(path for path in originals(result) if "Drums" in path.name)
    audio, _ = sf.read(stem, dtype="float32", always_2d=True)
    assert np.allclose(audio.T, drums[:, 24_000:120_000], atol=1e-6)
    stem = next(path for path in originals(result) if "Keys" in path.name)
    audio, _ = sf.read(stem, dtype="float32", always_2d=True)
    assert np.allclose(audio.T, np.tile(keys, 4), atol=1e-6)


def test_dawproject_group_equalizer_reaches_its_tracks(client: TestClient) -> None:
    def equalizer(name: str, hz: int, kind: str) -> str:
        return f"""<Devices><Equalizer deviceName="{name}" deviceRole="audioFX">
            <Band type="{kind}" order="4"><Freq unit="hertz" value="{hz}"/>
              <Gain unit="decibel" value="-6"/></Band></Equalizer></Devices>"""

    def lane(name: str) -> str:
        return f"""<Lanes track="{name}"><Clips>
          <Clip time="0" duration="1.0" contentTimeUnit="seconds">
            <Audio channels="2" duration="1.0" sampleRate="48000">
              <File path="audio/{name}.wav"/></Audio></Clip></Clips></Lanes>"""

    group = f"""
    <Track contentType="tracks" id="Bus" name="Bus">
      <Channel role="regular" id="Bus-channel">{equalizer("Bus EQ", 1000, "bell")}</Channel>
      {dawproject_track("Kick", channel=equalizer("Kick EQ", 40, "highPass"))}
      {dawproject_track("Snare")}
    </Track>"""
    files = {f"audio/{name}.wav": wav(noise(1.0, channels=2)) for name in ("Kick", "Snare")}
    data = dawproject(group, lane("Kick") + lane("Snare"), files)
    body = inspect(client, {"Song.dawproject": data})
    assert "Group effects were added to their tracks: Bus." in messages(body, "changed")
    tracks = session_of(client, commit(client, body["id"]))["tracks"]
    chains = {t["name"]: [effect["type"] for effect in t["effects"]] for t in tracks}
    # The track's own processing comes first, then the group's.
    assert chains == {"Kick": ["highpass", "eq"], "Snare": ["eq"]}


# Ableton Live


def test_ableton_set_with_warped_and_plain_clips(client: TestClient) -> None:
    markers = '<WarpMarker SecTime="0" BeatTime="0"/><WarpMarker SecTime="1" BeatTime="2"/>'
    plugin = """<PluginDevice><PluginDesc><Vst3PluginInfo><Name Value="Serum"/></Vst3PluginInfo>
      </PluginDesc></PluginDevice>"""
    data = ableton(
        ableton_track("Vox", ableton_clip("Samples/vox.wav", start=2, end=4, loop=(0.25, 9)))
        + ableton_track(
            "Beat",
            ableton_clip(
                "Samples/beat.wav",
                start=0,
                end=6,
                warped=True,
                loop=(0, 2),
                loop_on=True,
                markers=markers,
            ),
            devices=plugin,
        )
        + '<MidiTrack Id="7"><Name><EffectiveName Value="Lead"/></Name></MidiTrack>'
    )
    vox, beat = noise(2.0), noise(1.0, channels=2, seed=4)
    body = inspect(
        client,
        {
            "Set Project/Set.als": data,
            "Set Project/Samples/vox.wav": wav(vox),
            "Set Project/Samples/beat.wav": wav(beat),
        },
    )
    assert (body["application"], body["version"]) == ("Ableton Live", "12.0.5")
    assert [(t["name"], t["start_offset_seconds"], t["clips"]) for t in body["tracks"]] == [
        ("Vox", 1.0, 1),
        ("Beat", 0.0, 3),
    ]
    assert "Serum" in messages(body, "lost")
    assert "Render it to a stem" in messages(body, "lost")
    result = commit(client, body["id"])
    session = session_of(client, result)
    assert session["master"]["gain_db"] == pytest.approx(-6.02, abs=0.01)
    # Live plays a centred mono file at full level on both sides.
    expected = np.zeros((2, 3 * SR), dtype=np.float64)
    expected[:, SR : 2 * SR] += vox[:, 12_000:60_000]
    expected += np.tile(beat, 3)
    actual = mix(client, result)
    assert np.max(np.abs(actual - expected / 2)) < 1e-4


def test_tempo_map_follows_steps_and_ramps() -> None:
    steps = TempoMap([TempoPoint(0, 120), TempoPoint(4, 60)])
    assert steps.seconds(4) == pytest.approx(2)
    assert steps.seconds(6) == pytest.approx(4)
    ramp = TempoMap([TempoPoint(0, 60, True), TempoPoint(8, 120)])
    beats = np.linspace(0, 8, 100_001)
    exact = float(np.trapezoid(60 / (60 + 7.5 * beats), beats))
    assert ramp.seconds(8) == pytest.approx(exact, abs=1e-6)


# Missing audio


def test_missing_audio_is_reported_added_and_relinked(client: TestClient) -> None:
    project = reaper(
        reaper_track("A", reaper_item("C:\\Music\\one.wav")),
        reaper_track("B", reaper_item("/Users/x/two.wav")),
    )
    body = inspect(client, {"s.rpp": project, "one.wav": wav(noise(1.0))})
    assert [t["status"] for t in body["tracks"]] == ["ready", "missing"]
    assert body["missing"] == [{"reference": "/Users/x/two.wav", "tracks": ["B"], "candidates": []}]
    url = f"/api/imports/{body['id']}"
    refused = client.post(f"{url}/commit", json={"name": "Song"})
    assert refused.status_code == 409
    assert client.get("/api/projects").json()["items"] == []

    added = post(client, {"other name.wav": wav(sine(200, 1.0))}, f"{url}/files").json()
    assert len(added["missing"]) == 1
    relink = {"/Users/x/two.wav": "other name.wav"}
    linked = client.post(f"{url}/relink", json={"relink": relink}).json()
    assert linked["missing"] == []
    result = commit(client, body["id"], relink=relink)
    assert result["track_count"] == 2


@pytest.mark.parametrize("failure", ["too large", "unreadable"])
def test_an_addition_that_fails_changes_nothing(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    project = reaper(reaper_track("A", reaper_item("one.wav")))
    first = wav(sine(200, 1.0))
    body = inspect(client, {"s.rpp": project, "one.wav": first})
    folder = imports.imports_root() / body["id"]
    before = {path.name: path.read_bytes() for path in folder.iterdir()}

    # The first file replaces one that is there, and the second one fails.
    second: dict[str, bytes] = {"big.wav": wav(noise(8.0, channels=2))}
    if failure == "too large":
        monkeypatch.setattr(settings, "max_upload_mb", 1)
    else:
        second = {"other.zip": b"not a zip"}
    url = f"/api/imports/{body['id']}/files"
    assert post(client, {"one.wav": wav(sine(900, 1.0)), **second}, url).status_code == 422
    assert {path.name: path.read_bytes() for path in folder.iterdir()} == before

    # Trying again works, and the replaced file goes.
    monkeypatch.undo()
    replacement = wav(sine(900, 1.0))
    assert post(client, {"one.wav": replacement}, url).status_code < 300
    assert len(list(folder.iterdir())) == len(before)
    result = commit(client, body["id"])
    assert [path.read_bytes() for path in originals(result)] == [replacement]


def test_import_without_missing_audio_needs_consent(client: TestClient) -> None:
    project = reaper(
        reaper_track("A", reaper_item("one.wav")), reaper_track("B", reaper_item("two.wav"))
    )
    body = inspect(client, {"s.rpp": project, "one.wav": wav(noise(1.0))})
    result = commit(client, body["id"], allow_missing=True)
    assert result["track_count"] == 1
    assert result["report"]["missing"] == ["two.wav"]


def test_files_with_the_same_name_are_not_guessed(client: TestClient) -> None:
    project = reaper(reaper_track("A", reaper_item("take.wav")))
    files = {
        "s.rpp": project,
        "one/take.wav": wav(noise(1.0)),
        "two/take.wav": wav(noise(1.0)),
    }
    body = inspect(client, files)
    assert body["missing"][0]["candidates"] == ["one/take.wav", "two/take.wav"]
    # Folders in the project decide when they can.
    files["s.rpp"] = reaper(reaper_track("A", reaper_item("two/take.wav")))
    assert inspect(client, files)["missing"] == []


# Unsafe or broken input


@pytest.mark.parametrize("name", ["../evil.wav", "/etc/evil.wav", "a/../../evil.wav", "C:\\e.wav"])
def test_unsafe_paths_are_refused(client: TestClient, name: str) -> None:
    audio = wav(noise(0.1))
    assert post(client, {name: audio}).status_code == 422
    assert post(client, {"stems.zip": archive({name: audio})}).status_code == 422
    assert_nothing_staged()


def test_archives_are_bounded(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    bomb = tmp_path / "bomb.zip"
    bomb.write_bytes(archive({"zeros.bin": bytes(8 << 20)}))
    (tmp_path / "a").mkdir()
    with pytest.raises(ProjectImportError, match="suspiciously"):
        safe.unpack(bomb, tmp_path / "a", 1 << 30)
    (tmp_path / "b").mkdir()
    with pytest.raises(ProjectImportError, match="more than 1 MB"):
        safe.unpack(bomb, tmp_path / "b", 1 << 20)
    # Silence compresses just as well and is fine.
    silent = archive({"a.wav": wav(silence(20.0, channels=2)), "b.wav": wav(noise(0.5))})
    assert len(inspect(client, {"stems.zip": silent})["tracks"]) == 2
    monkeypatch.setattr(settings, "max_upload_mb", 1)
    assert post(client, {"stems.zip": silent}).status_code == 422


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("song.rpp", b"hello"),
        ("song.rpp", b"<REAPER_PROJECT 0.1\n <TRACK\n"),
        ("song.als", b"not gzip"),
        ("song.dawproject", b"not a zip"),
        ("song.dawproject", archive({"readme.txt": "hi"})),
        ("song.dawproject", archive({"project.xml": "<Project>"})),
        (
            "song.dawproject",
            archive({"project.xml": '<!DOCTYPE a [<!ENTITY x "y">]><Project>&x;</Project>'}),
        ),
        ("stems.zip", archive({"readme.txt": "hi"})),
        ("broken.wav", b"RIFFnope"),
        ("song.flp", b"FLhd"),
    ],
)
def test_broken_files_are_refused_with_a_reason(client: TestClient, name: str, data: bytes) -> None:
    response = post(client, {name: data})
    assert response.status_code == 422
    assert response.json()["detail"]
    assert str(settings.data_dir) not in response.text
    assert_nothing_staged()


def test_unknown_and_foreign_import_ids(client: TestClient) -> None:
    for import_id in ("0" * 32, "..%2Fprojects", "manifest.json"):
        assert client.delete(f"/api/imports/{import_id}").status_code == 404


def test_discard_and_cleanup(client: TestClient) -> None:
    body = inspect(client, {"a.wav": wav(noise(0.1))})
    assert client.delete(f"/api/imports/{body['id']}").status_code == 204
    assert_nothing_staged()
    old = inspect(client, {"a.wav": wav(noise(0.1))})["id"]
    past = time.time() - 2 * imports.STALE_SECONDS
    os.utime(imports.imports_root() / old, (past, past))
    new = inspect(client, {"a.wav": wav(noise(0.1))})["id"]
    assert [folder.name for folder in imports.imports_root().iterdir()] == [new]


def test_a_failed_import_leaves_nothing_behind(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = inspect(client, {"a.wav": wav(noise(0.1)), "b.wav": wav(noise(0.1))})

    def fail(*_: object) -> None:
        raise imports.ProjectImportError("Disk is full")

    monkeypatch.setattr(imports, "_keep_source", fail)
    response = client.post(f"/api/imports/{body['id']}/commit", json={"name": "Song"})
    assert response.status_code == 422
    assert client.get("/api/projects").json()["items"] == []
    assert not list(settings.projects_dir.iterdir())
    monkeypatch.undo()
    # The files are still waiting, so the user can try again.
    assert commit(client, body["id"])["track_count"] == 2


def test_the_import_is_the_first_version(client: TestClient) -> None:
    body = inspect(
        client,
        {
            "s.rpp": reaper(reaper_track("A", reaper_item("a.wav"), volume=0.5)),
            "a.wav": wav(noise(1.0)),
        },
    )
    result = commit(client, body["id"])
    base = f"/api/projects/{result['project_id']}/sessions/{result['session_id']}"
    revisions = client.get(f"{base}/revisions").json()
    assert revisions["items"][-1]["summary"] == "Imported from REAPER"


def test_the_assistant_knows_what_was_left_behind(client: TestClient) -> None:
    effects = '<FXCHAIN\n <VST "VST3: Glue (Acme)" glue.vst3 0 ""\n >\n >'
    project = reaper(reaper_track("Bass", reaper_item("a.wav"), extra=effects))
    result = commit(client, inspect(client, {"s.rpp": project, "a.wav": wav(noise(1.0))})["id"])
    with TestingSession() as db:
        facts = load_facts(db, result["project_id"], result["session_id"])
    assert facts.imported_from == "REAPER"
    assert facts.not_imported == ("Bass: Plugins are not carried over: Glue (Acme).",)
