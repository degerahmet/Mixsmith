"""Tempo, key, and sections: known answers on generated songs, honest gaps, API, and tool."""

from functools import cache
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app import demo_song
from app.audio import dsp, structure
from app.audio.structure import RATE
from app.tools.registry import ProjectScope, ToolContext
from app.tools.studio import REGISTRY
from tests.audio_signals import write_file
from tests.conftest import TestingSession

Mono = np.ndarray


def drums(bpm: float, seconds: float, seed: int = 0) -> Mono:
    """Kick on 1 and 3, snare on 2 and 4, eighth-note hats."""
    rng = np.random.default_rng(seed)
    t = np.arange(RATE // 10) / RATE
    kick = np.sin(2 * np.pi * 60 * t) * np.exp(-t * 30)
    snare = rng.standard_normal(t.size) * np.exp(-t * 30) * 0.5
    hat = rng.standard_normal(t.size) * np.exp(-t * 60) * 0.3
    out = np.zeros(round(seconds * RATE))
    step = 30 / bpm
    for index in range(int(seconds / step)):
        at = int(index * step * RATE)
        if at + t.size >= out.size:
            break
        out[at : at + t.size] += hat + {0: kick, 2: snare}.get(index % 4, 0)
    return out * 0.4


def chords(tonic: int, mode: str, seconds: float) -> Mono:
    """I, IV, V, I (or i, iv, v, i), two seconds each."""
    third = 4 if mode == "major" else 3
    t = np.arange(2 * RATE) / RATE
    out = np.zeros(round(seconds * RATE))
    for index in range(int(seconds / 2)):
        root = (0, 5, 7, 0)[index % 4]
        for step in (0, third, 7):
            hz = 220 * 2 ** ((tonic - 9 + root + step) / 12)
            for partial in range(1, 7):
                wave = np.sin(2 * np.pi * hz * partial * t) / partial * np.exp(-t) * 0.05
                out[index * 2 * RATE : (index + 1) * 2 * RATE] += wave
    return out


@pytest.mark.parametrize("bpm", [72.5, 85, 96, 118.3, 128, 140, 150])
def test_tempo_of_a_beat(bpm: float) -> None:
    tempo = structure.estimate_tempo(drums(bpm, 30))
    assert tempo is not None
    assert tempo.bpm == pytest.approx(bpm, abs=0.3)
    assert tempo.confidence > 0.5


@pytest.mark.parametrize("bpm", [61, 174])
def test_very_slow_and_fast_beats_name_the_other_reading(bpm: float) -> None:
    tempo = structure.estimate_tempo(drums(bpm, 30))
    assert tempo is not None
    assert any(value == pytest.approx(bpm, abs=0.5) for value in [tempo.bpm, *tempo.alternatives])


@pytest.mark.parametrize("mode", ["major", "minor"])
@pytest.mark.parametrize("tonic", range(12))
def test_key_of_a_progression(tonic: int, mode: str) -> None:
    key = structure.estimate_key(chords(tonic, mode, 16) + 0.3 * drums(120, 16))
    assert key is not None and key.name == f"{structure.NOTES[tonic]} {mode}"


def test_the_relative_key_is_always_named() -> None:
    key = structure.estimate_key(chords(0, "major", 16))
    assert key is not None and key.alternatives[0] == "A minor"
    key = structure.estimate_key(chords(9, "minor", 16))
    assert key is not None and key.alternatives[0] == "C major"


def test_no_answer_where_there_is_none() -> None:
    noise = np.random.default_rng(1).standard_normal(20 * RATE) * 0.1
    tone = 0.3 * np.sin(2 * np.pi * 440 * np.arange(20 * RATE) / RATE)
    assert structure.estimate_tempo(noise) is None
    assert structure.estimate_tempo(tone) is None
    assert structure.estimate_key(noise) is None
    assert structure.estimate_key(drums(120, 20)) is None
    for audio in (np.zeros(20 * RATE), noise[: 3 * RATE], np.zeros(0)):
        result = structure.analyze(audio)
        assert (result.tempo, result.key, result.sections) == (None, None, [])


@cache
def song() -> Mono:
    """Quiet, loud, quiet, loud, chords only: 16 seconds each."""
    chord, beat = chords(0, "major", 16), drums(120, 16)
    hiss = np.random.default_rng(2).standard_normal(chord.size) * 0.03
    quiet, loud = 0.6 * chord + 0.4 * beat, 1.5 * chord + 1.3 * beat + hiss
    return np.concatenate([quiet, loud, quiet, loud, chord])


def test_sections_are_found_and_repeats_share_a_letter() -> None:
    result = structure.analyze(song())
    assert [s.label for s in result.sections] == ["A", "B", "A", "B", "C"]
    starts = [s.start_seconds for s in result.sections]
    assert starts == pytest.approx([0, 16, 32, 48, 64], abs=0.2)
    assert result.sections[-1].end_seconds == pytest.approx(80, abs=0.01)
    assert result.sections[1].level_db > result.sections[0].level_db + 6
    assert structure.analyze(song()) == result
    names = [s.name for s in structure.name_sections(result.sections)]
    assert names == ["A", "B", "A 2", "B 2", "C"]


def test_a_steady_song_is_one_section() -> None:
    steady = structure.analyze(chords(0, "major", 40) + drums(120, 40))
    assert len(steady.sections) == 1


def test_the_demo_song() -> None:
    """96 BPM, A minor (or its relative C major), and a lead that enters after 16 beats."""
    stems = [
        dsp.resample(make(), demo_song.RATE, RATE).mean(axis=0) for *_, make in demo_song.STEMS
    ]
    result = structure.analyze(np.sum(stems, axis=0, dtype=np.float64))
    assert result.tempo is not None and result.tempo.bpm == pytest.approx(96, abs=0.2)
    assert result.key is not None
    assert "A minor" in [result.key.name, *result.key.alternatives[:1]]
    assert result.sections[1].start_seconds == pytest.approx(16 * demo_song.BEAT, abs=0.2)


# API and tool


@pytest.fixture
def project(client: TestClient, tmp_path: Path) -> dict[str, Any]:
    body: dict[str, Any] = client.post("/api/projects", json={"name": "Song"}).json()
    body["url"] = f"/api/projects/{body['id']}/sessions/{body['sessions'][0]['id']}"
    audio = song()[None, :].astype(np.float32)
    data = write_file(tmp_path / "s.wav", audio, sample_rate=RATE).read_bytes()
    response = client.post(f"{body['url']}/tracks", files=[("files", ("song.wav", data))])
    assert response.status_code == 201, response.text
    body["track"] = response.json()["tracks"][0]
    return body


def test_structure_api(client: TestClient, project: dict[str, Any]) -> None:
    url = f"{project['url']}/structure"
    revisions = f"{project['url']}/revisions"
    before = client.get(revisions).json()["session_revision"]
    assert client.get(url).json() == {"estimate": None, "sections": [], "edited": False}
    found = client.post(url).json()
    assert found["estimate"]["tempo"]["bpm"] == pytest.approx(120, abs=0.3)
    assert [s["name"] for s in found["sections"]] == ["A", "B", "A 2", "B 2", "C"]
    assert client.get(url).json() == found

    # The user's names win, survive a new estimate, and can be dropped again.
    named = [{**found["sections"][0], "name": "Verse"}, {**found["sections"][1], "name": "Chorus"}]
    saved = client.put(f"{project['url']}/sections", json={"sections": named}).json()
    assert saved["edited"] and saved["sections"] == named
    assert client.post(url).json()["sections"] == named
    bad = [
        [{"name": "A", "start_seconds": 5, "end_seconds": 5}],
        [
            {"name": "A", "start_seconds": 0, "end_seconds": 9},
            {"name": "B", "start_seconds": 8, "end_seconds": 12},
        ],
        [
            {"name": "A", "start_seconds": 0, "end_seconds": 9},
            {"name": "a", "start_seconds": 9, "end_seconds": 12},
        ],
        [{"name": " ", "start_seconds": 0, "end_seconds": 9}],
    ]
    for sections in bad:
        response = client.put(f"{project['url']}/sections", json={"sections": sections})
        assert response.status_code == 422, sections
    assert client.put(f"{project['url']}/sections", json={"sections": []}).json() == found

    # A moved track makes the estimate stale, but nothing here is a change to the mix.
    assert client.get(revisions).json()["session_revision"] == before
    track = f"/api/projects/{project['id']}/tracks/{project['track']['id']}"
    client.patch(track, json={"gain_db": -6})
    assert client.get(url).json()["estimate"] is not None
    client.patch(track, json={"start_offset_seconds": 2.0})
    assert client.get(url).json()["estimate"] is None
    moved = client.post(url).json()["sections"]
    assert moved[-1]["end_seconds"] == pytest.approx(82, abs=0.05)


def test_structure_tool(client: TestClient, project: dict[str, Any]) -> None:
    context = ToolContext(session_factory=TestingSession, scope=ProjectScope.only(project["id"]))
    arguments = {"project_id": project["id"], "session_id": project["sessions"][0]["id"]}
    result = REGISTRY.call("analyze_structure", arguments, context)
    assert result["ok"], result
    assert result["result"]["key"]["name"] == "C major"
    assert len(result["result"]["sections"]) == 5
    assert result["result"]["sections_named_by_user"] is False
