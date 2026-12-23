"""Level automation: the curve, the mix, history, undo, and the assistant's tool."""

from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import select

from app.agents.toolbox import Toolbox
from app.audio import mixer
from app.audio.automation import (
    LevelChange,
    apply_automation,
    curve_points,
    parse_automation,
    set_level,
)
from app.audio.effects import parse_chain
from app.audio.routing import Bus, Send
from app.models import AudioSession, Project
from app.services import history, tracks
from app.tools.studio import REGISTRY
from tests.audio_signals import SR, level_db, sine, write_file
from tests.conftest import TestingSession


def change(start: float, end: float, gain: float, fade: float = 0.05) -> LevelChange:
    return LevelChange(start_seconds=start, end_seconds=end, gain_db=gain, fade_seconds=fade)


# The curve


def test_curve_fades_are_centered_on_the_edges() -> None:
    assert curve_points([]) == []
    assert curve_points([change(10, 20, -6, 1)]) == [
        (0, 0),
        (9.5, 0),
        (10.5, -6),
        (19.5, -6),
        (20.5, 0),
    ]


def test_neighbors_go_straight_from_one_level_to_the_next() -> None:
    points = curve_points([change(0, 10, -6, 1), change(10, 20, 3, 2)])
    # No fade at the very start, and no visit to 0 dB in between.
    assert points == [(0, -6), (9, -6), (11, 3), (19, 3), (21, 0)]


def test_long_fades_never_meet() -> None:
    points = curve_points([change(5, 6, -6, 10), change(6.5, 9, 4, 10)])
    times = [at for at, _ in points]
    assert times == sorted(times)
    assert (5.5, -6) in points


def test_set_level_replaces_what_was_there() -> None:
    old = [change(0, 10, -3), change(20, 30, 2)]
    assert set_level(old, change(5, 25, 4)) == [
        change(0, 5, -3),
        change(5, 25, 4),
        change(25, 30, 2),
    ]
    assert set_level(old, change(3, 6, 0)) == [change(0, 3, -3), change(6, 10, -3), old[1]]
    assert set_level([change(5, 9, 4)], change(5, 9, 0)) == []


def test_bad_changes_are_refused() -> None:
    with pytest.raises(ValidationError):
        change(5, 5.01, 1)
    with pytest.raises(ValidationError):
        change(5, 6, 13)
    with pytest.raises(ValueError, match="overlap"):
        parse_automation([change(0, 5, 1).model_dump(), change(4, 6, 1).model_dump()])


def test_apply_is_the_same_wherever_the_clip_starts() -> None:
    """Longer than one chunk, with the clip before and after time zero."""
    audio = np.ones((2, 5 * SR), dtype=np.float32)
    changes = [change(1, 3, -6, 0.5)]
    whole = apply_automation(audio, changes, SR, 0)
    assert whole.dtype == np.float32 and audio.min() == 1
    np.testing.assert_allclose(whole[:, 2 * SR], 10 ** (-6 / 20), rtol=1e-5)
    np.testing.assert_allclose(whole[:, SR], 10 ** (-3 / 20), rtol=1e-5)  # half way, in dB
    late = apply_automation(audio, changes, SR, SR)
    np.testing.assert_allclose(late[:, : 4 * SR], whole[:, SR:], rtol=1e-6)
    early = apply_automation(audio, changes, SR, -SR)
    np.testing.assert_allclose(early[:, SR:], whole[:, : 4 * SR], rtol=1e-6)
    # No step anywhere: the steepest part is 6 dB in half a second.
    assert np.abs(np.diff(whole)).max() < 1e-4


# In the mix


def test_automation_comes_after_effects_and_before_sends(tmp_path: Path) -> None:
    path = write_file(tmp_path / "a.wav", sine(440.0, 3.0, amplitude=0.5), subtype="FLOAT")
    chain = parse_chain([{"type": "compressor", "threshold_db": -30, "ratio": 8}])
    levels = (change(1, 2, -12),)
    buses = [Bus(id="fx", name="FX")]

    def mix(**settings: Any) -> np.ndarray:
        track = mixer.MixTrack(path=path, effects=chain, **settings)
        return mixer.render([track], mixer.MasterBus(), mixer.RenderOptions(), buses=buses)

    middle = slice(round(1.2 * SR), round(1.8 * SR))
    plain, lower = mix(), mix(automation=levels)
    # A full 12 dB: before the compressor, most of it would be made up again.
    assert level_db(lower[:, middle]) == pytest.approx(level_db(plain[:, middle]) - 12, abs=0.05)
    np.testing.assert_allclose(lower[:, : SR // 2], plain[:, : SR // 2], atol=1e-6)
    send = (Send(bus="fx", level_db=0.0),)
    np.testing.assert_allclose(mix(automation=levels, sends=send), 2 * lower, atol=1e-5)


# The API, history, and undo


@pytest.fixture
def studio(client: TestClient, tmp_path: Path) -> dict[str, Any]:
    body: dict[str, Any] = client.post("/api/projects", json={"name": "Song"}).json()
    body["session_id"] = body["sessions"][0]["id"]
    body["base"] = f"/api/projects/{body['id']}"
    url = f"{body['base']}/sessions/{body['session_id']}"
    body["url"] = url
    body["tracks"] = []
    for name in ("Keys", "Vocal"):
        data = write_file(tmp_path / f"{name}.wav", sine(440.0, 10.0)).read_bytes()
        response = client.post(f"{url}/tracks", files=[("files", (f"{name}.wav", data))])
        body["tracks"].append(response.json()["tracks"][0]["id"])
    sections = [
        {"name": "Verse", "start_seconds": 0, "end_seconds": 4},
        {"name": "Chorus", "start_seconds": 4, "end_seconds": 10},
    ]
    assert client.put(f"{url}/sections", json={"sections": sections}).status_code == 200
    return body


def levels(client: TestClient, studio: dict[str, Any]) -> list[list[tuple[float, float, float]]]:
    return [
        [(c["start_seconds"], c["end_seconds"], c["gain_db"]) for c in track["automation"]]
        for track in client.get(f"{studio['url']}/tracks").json()
    ]


def test_automation_api_and_history(client: TestClient, studio: dict[str, Any]) -> None:
    with TestingSession() as db:
        state = history.capture_state(db, studio["session_id"])
    assert all("automation" not in track for track in state["tracks"])

    track = f"{studio['base']}/tracks/{studio['tracks'][0]}"
    body = client.patch(
        track, json={"automation": [{"start_seconds": 4, "end_seconds": 10, "gain_db": 2}]}
    ).json()
    assert body["automation"][0]["fade_seconds"] == 0.05
    assert body["level_curve"][:3] == [[0, 0], [3.975, 0], [4.025, 2]]
    items = client.get(f"{studio['url']}/revisions").json()["items"]
    assert items[0]["summary"] == "Keys: level from 0:04 to 0:10 +2 dB"
    overlap = [
        {"start_seconds": 0, "end_seconds": 5, "gain_db": 1},
        {"start_seconds": 4, "end_seconds": 6, "gain_db": 1},
    ]
    assert client.patch(track, json={"automation": overlap}).status_code == 422
    assert client.patch(track, json={"automation": None}).status_code == 422

    def restore(revision: dict[str, Any]) -> None:
        now = client.get(f"{studio['url']}/revisions").json()["session_revision"]
        response = client.post(
            f"{studio['url']}/revisions/{revision['id']}/restore",
            json={"expected_revision": now},
        )
        assert response.status_code == 200, response.text

    restore(items[1])
    assert levels(client, studio) == [[], []]
    restore(items[0])
    assert levels(client, studio) == [[(4, 10, 2)], []]


def test_tool_sets_a_section_for_several_tracks_and_undo_clears_it(
    client: TestClient, studio: dict[str, Any]
) -> None:
    with TestingSession() as db:
        saved = tracks.capture_mix_settings(db.scalars(select(AudioSession)).one())
    box = Toolbox(
        REGISTRY, TestingSession, project_id=studio["id"], session_id=studio["session_id"]
    )
    both = studio["tracks"]
    result = box.call("set_section_level", {"track_ids": both, "section": "chorus", "gain_db": 2})
    assert result["ok"], result
    assert result["result"]["revision"] == saved["revision"] + 1
    assert levels(client, studio) == [[(4, 10, 2)], [(4, 10, 2)]]
    timed = {"track_ids": both[:1], "start_seconds": 8, "end_seconds": 10, "gain_db": 0}
    assert box.call("set_section_level", timed)["ok"]
    assert levels(client, studio) == [[(4, 8, 2)], [(4, 10, 2)]]

    for arguments, code in (
        ({"track_ids": both, "section": "Bridge", "gain_db": 1}, "not_found"),
        ({"track_ids": both, "gain_db": 1}, "invalid_arguments"),
        ({"track_ids": both, "section": "Verse", "start_seconds": 1, "gain_db": 1}, None),
        ({"track_ids": both, "start_seconds": 5, "end_seconds": 2, "gain_db": 1}, None),
        ({"track_ids": [999], "section": "Verse", "gain_db": 1}, "not_found"),
        ({"track_ids": both, "section": "Verse", "gain_db": 9}, "unsafe_value"),
    ):
        refused = box.call("set_section_level", arguments)
        assert not refused["ok"], arguments
        assert code is None or refused["error"]["code"] == code, refused

    with TestingSession() as db:
        session = db.scalars(select(AudioSession)).one()
        project = db.get_one(Project, session.project_id)
        tracks.restore_mix_settings(db, project, session, saved, expected_revision=session.revision)
    assert levels(client, studio) == [[], []]
