"""Buses and sends: routing in the mixer, the API, history, undo, and the assistant's tools."""

from pathlib import Path
from typing import Any

import numpy as np
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.agents.toolbox import Toolbox, compact_tool
from app.audio import mixer
from app.audio.effects import parse_chain
from app.audio.routing import Bus, Send
from app.models import AudioSession, Project
from app.services import history, tracks
from app.tools.studio import REGISTRY
from tests.audio_signals import SR, level_db, sine, write_file
from tests.conftest import TestingSession


def stem(tmp_path: Path, name: str, audio: np.ndarray) -> Path:
    return write_file(tmp_path / name, audio, subtype="FLOAT")


def mix(items: list[mixer.MixTrack], buses: list[Bus]) -> np.ndarray:
    return mixer.render(items, mixer.MasterBus(), mixer.RenderOptions(), buses=buses)


def test_an_empty_bus_changes_nothing(tmp_path: Path) -> None:
    path = stem(tmp_path, "a.wav", sine(440.0, 1.0, amplitude=0.5))
    direct = mix([mixer.MixTrack(path=path, pan=0.3)], [])
    grouped = mix([mixer.MixTrack(path=path, pan=0.3, output_bus="a")], [Bus(id="a", name="A")])
    np.testing.assert_allclose(grouped, direct, atol=1e-6)


def test_bus_gain_mute_and_effects_reach_only_its_tracks(tmp_path: Path) -> None:
    low = stem(tmp_path, "low.wav", sine(100.0, 1.0, amplitude=0.25))
    high = stem(tmp_path, "high.wav", sine(5000.0, 1.0, amplitude=0.25))
    items = [mixer.MixTrack(path=low, output_bus="g"), mixer.MixTrack(path=high)]
    alone = mix(items[1:], [])

    quieter = mix(items, [Bus(id="g", name="G", gain_db=-6.0)]) - alone
    assert abs(level_db(quieter) - level_db(mix(items[:1], [])) + 6.0) < 0.05
    np.testing.assert_allclose(mix(items, [Bus(id="g", name="G", mute=True)]), alone, atol=1e-6)
    chain = parse_chain([{"type": "highpass", "frequency_hz": 1000, "slope_db_per_octave": 24}])
    filtered = mix(items, [Bus(id="g", name="G", effects=chain)]) - alone
    assert level_db(filtered[:, SR // 2 :]) < level_db(quieter) - 40


def test_a_send_adds_a_copy_after_the_fader(tmp_path: Path) -> None:
    path = stem(tmp_path, "a.wav", sine(440.0, 1.0, amplitude=0.25))
    buses = [Bus(id="fx", name="FX")]

    def sent(gain_db: float) -> np.ndarray:
        track = mixer.MixTrack(path=path, gain_db=gain_db, sends=(Send(bus="fx", level_db=-6.0),))
        dry = mix([mixer.MixTrack(path=path, gain_db=gain_db)], [])
        return mix([track], buses) - dry

    assert abs(level_db(sent(0.0)) - level_db(mix([mixer.MixTrack(path=path)], [])) + 6.0) < 0.05
    assert abs(level_db(sent(-10.0)) - level_db(sent(0.0)) + 10.0) < 0.05


def test_offset_tracks_stay_aligned_on_a_bus(tmp_path: Path) -> None:
    click = np.zeros((1, SR), dtype=np.float32)
    click[0, 100] = 0.5
    path = stem(tmp_path, "c.wav", click)
    out = mix(
        [mixer.MixTrack(path=path, start_offset_seconds=0.5, output_bus="g")],
        [Bus(id="g", name="G")],
    )
    assert int(np.argmax(np.abs(out[0]))) == SR // 2 + 100


# API and history


def base(studio: dict[str, Any]) -> str:
    return f"/api/projects/{studio['id']}/sessions/{studio['session_id']}"


def routes(client: TestClient, studio: dict[str, Any]) -> list[tuple[str | None, list[Any]]]:
    items = client.get(f"{base(studio)}/tracks").json()
    return [(track["output_bus"], track["sends"]) for track in items]


def add_bus(client: TestClient, studio: dict[str, Any], name: str, *ids: int) -> dict[str, Any]:
    response = client.post(f"{base(studio)}/buses", json={"name": name, "track_ids": ids})
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def track_ids(client: TestClient, studio: dict[str, Any]) -> list[int]:
    return [track["id"] for track in client.get(f"{base(studio)}/tracks").json()]


def test_bus_life_cycle(client: TestClient, studio: dict[str, Any]) -> None:
    one, two, *_ = track_ids(client, studio)
    group = add_bus(client, studio, "Band", one, two)
    fx = add_bus(client, studio, "Room")
    track = f"/api/projects/{studio['id']}/tracks/{one}"
    send = {"bus": fx["id"], "level_db": -9.0}
    assert client.patch(track, json={"sends": [send]}).status_code == 200
    changed = client.patch(
        f"{base(studio)}/buses/{group['id']}",
        json={"gain_db": -2.0, "effects": [{"type": "compressor"}]},
    )
    assert changed.json()["gain_db"] == -2.0
    assert changed.json()["effects"][0]["type"] == "compressor"
    assert routes(client, studio)[0] == (group["id"], [send])

    # Routing must lead somewhere, once.
    for bad in (
        {"output_bus": "nope"},
        {"sends": [{"bus": "nope"}]},
        {"sends": [{"bus": group["id"]}]},
        {"sends": [send, send]},
        {"sends": None},
    ):
        assert client.patch(track, json=bad).status_code == 422, bad
    url = f"{base(studio)}/buses/{group['id']}"
    assert client.patch(url, json={"effects": [{"type": "sidechain"}]}).status_code == 422
    assert client.patch(f"{base(studio)}/buses/nope", json={"mute": True}).status_code == 404

    # Removing a bus sends its tracks to the master and drops sends to it.
    assert client.delete(url).status_code == 204
    assert client.delete(f"{base(studio)}/buses/{fx['id']}").status_code == 204
    assert all(route == (None, []) for route in routes(client, studio))
    assert client.get(f"{base(studio)}/buses").json() == []


def test_buses_are_in_the_history_and_come_back(client: TestClient, studio: dict[str, Any]) -> None:
    before = client.get(f"{base(studio)}/revisions").json()["items"][0]
    one, *_ = track_ids(client, studio)
    bus = add_bus(client, studio, "Band", one)
    client.patch(f"{base(studio)}/buses/{bus['id']}", json={"mute": True})
    items = client.get(f"{base(studio)}/revisions").json()["items"]
    assert items[0]["changes"] == ["Band bus: muted"]
    assert "Added bus Band" in items[1]["changes"]
    assert any(line.endswith("output to Band") for line in items[1]["changes"])

    def restore(entry: dict[str, Any]) -> None:
        revision = client.get(f"{base(studio)}/revisions").json()["session_revision"]
        response = client.post(
            f"{base(studio)}/revisions/{entry['id']}/restore",
            json={"expected_revision": revision},
        )
        assert response.status_code in (200, 201), response.text

    restore(before)
    assert client.get(f"{base(studio)}/buses").json() == []
    assert routes(client, studio)[0] == (None, [])
    restore(items[1])
    assert client.get(f"{base(studio)}/buses").json() == [bus]
    assert routes(client, studio)[0] == (bus["id"], [])


def test_sessions_without_buses_keep_their_old_state(
    client: TestClient, studio: dict[str, Any]
) -> None:
    """Histories written before buses existed must still match the sessions they describe."""
    with TestingSession() as db:
        state = history.capture_state(db, studio["session_id"])
    assert "buses" not in state
    assert all("output_bus" not in t and "sends" not in t for t in state["tracks"])


def test_undo_puts_routing_back(client: TestClient, studio: dict[str, Any]) -> None:
    one, *_ = track_ids(client, studio)
    kept = add_bus(client, studio, "Band", one)
    with TestingSession() as db:
        session = db.scalars(select(AudioSession)).one()
        project = db.get_one(Project, session.project_id)
        saved = tracks.capture_mix_settings(session)
    client.delete(f"{base(studio)}/buses/{kept['id']}")
    add_bus(client, studio, "New", one)
    with TestingSession() as db:
        session = db.scalars(select(AudioSession)).one()
        project = db.get_one(Project, session.project_id)
        tracks.restore_mix_settings(db, project, session, saved, expected_revision=session.revision)
    assert client.get(f"{base(studio)}/buses").json() == [kept]
    assert routes(client, studio)[0] == (kept["id"], [])


# The assistant's tools


def test_tools_build_a_group_and_a_shared_effect(
    client: TestClient, studio: dict[str, Any]
) -> None:
    one, two, *_ = track_ids(client, studio)
    box = Toolbox(
        REGISTRY, TestingSession, project_id=studio["id"], session_id=studio["session_id"]
    )

    def call(tool: str, **arguments: Any) -> dict[str, Any]:
        result = box.call(tool, arguments)
        assert result["ok"], result
        body: dict[str, Any] = result["result"]
        return body

    group = call("create_bus", name="Band", track_ids=[one, two])
    assert group["track_ids"] == [one, two]
    room = call("create_bus", name="Room")["bus"]["id"]
    added = call("apply_reverb", bus_id=room, wet_level=0.5)
    assert added["target"] == "bus" and added["bus_id"] == room
    call("set_track_send", track_id=one, bus_id=room, level_db=-15)
    call("update_effect", bus_id=room, index=0, changes={"wet_level": 0.4})
    unsafe = box.call("update_effect", {"bus_id": room, "index": 0, "changes": {"wet_level": 0.9}})
    assert unsafe["error"]["code"] == "unsafe_value"
    jump = box.call("update_bus", {"bus_id": group["bus"]["id"], "gain_db": -20})
    assert jump["error"]["code"] == "unsafe_value"
    call("update_bus", bus_id=group["bus"]["id"], gain_db=-2)

    # Going through the bus replaces the send to it.
    moved = call("set_track_output", track_id=one, bus_id=room)["track"]
    assert moved["output_bus"] == room and moved["sends"] == []
    call("remove_bus", bus_id=room)
    assert routes(client, studio)[:2] == [(None, []), (group["bus"]["id"], [])]
    missing = box.call("remove_bus", {"bus_id": room})
    assert missing["error"]["code"] == "not_found"


def test_bus_target_is_shown_only_when_it_is_useful() -> None:
    spec = REGISTRY.get("apply_eq")
    assert "bus_id" not in compact_tool(spec)["function"]["parameters"]["properties"]
    shown = compact_tool(spec, buses=True)["function"]["parameters"]["properties"]
    assert "bus_id" in shown
