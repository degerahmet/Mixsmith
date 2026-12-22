"""Offline multitrack rendering: alignment, mute and solo, resampling, master bus."""

import hashlib
from pathlib import Path

import numpy as np
import pytest

from app.audio import io, mixer
from app.audio.effects import parse_chain
from app.audio.types import AudioError
from tests.audio_signals import SR, impulse, level_db, noise, sine, write_file


def stem(tmp_path: Path, name: str, audio: np.ndarray, sample_rate: int = SR) -> Path:
    return write_file(tmp_path / name, audio, sample_rate=sample_rate, subtype="FLOAT")


def options(**fields: object) -> mixer.RenderOptions:
    return mixer.RenderOptions(**fields)  # type: ignore[arg-type]


def first_sample(audio: np.ndarray) -> int:
    return int(np.flatnonzero(np.abs(audio).max(axis=0) > 1e-3)[0])


def test_start_offsets_place_tracks_on_the_timeline(tmp_path: Path) -> None:
    a = stem(tmp_path, "a.wav", impulse(1.0, 0.0))
    b = stem(tmp_path, "b.wav", impulse(1.0, 0.0))
    out = mixer.render(
        [mixer.MixTrack(a), mixer.MixTrack(b, start_offset_seconds=0.25)],
        mixer.MasterBus(),
        options(),
    )
    assert out.shape == (2, int(1.25 * SR))
    hits = np.flatnonzero(np.abs(out[0]) > 1e-3)
    assert hits.tolist() == [0, int(0.25 * SR)]


def test_negative_offset_trims_the_start(tmp_path: Path) -> None:
    track = stem(tmp_path, "a.wav", impulse(1.0, 0.5))
    out = mixer.render(
        [mixer.MixTrack(track, start_offset_seconds=-0.2)], mixer.MasterBus(), options()
    )
    assert out.shape[1] == int(0.8 * SR)
    assert first_sample(out) == int(0.3 * SR)


def test_mono_tracks_pan_with_constant_power(tmp_path: Path) -> None:
    track = stem(tmp_path, "a.wav", sine(amplitude=0.5))
    center = mixer.render([mixer.MixTrack(track)], mixer.MasterBus(), options())
    assert level_db(center[0]) == pytest.approx(level_db(sine(amplitude=0.5)) - 3.01, abs=0.01)
    left = mixer.render([mixer.MixTrack(track, pan=-1.0)], mixer.MasterBus(), options())
    assert np.abs(left[1]).max() < 1e-6


def test_mute_and_solo(tmp_path: Path) -> None:
    a = mixer.MixTrack(stem(tmp_path, "a.wav", sine(100.0)), name="a")
    b = mixer.MixTrack(stem(tmp_path, "b.wav", sine(200.0)), name="b")
    c = mixer.MixTrack(stem(tmp_path, "c.wav", sine(300.0)), name="c")
    assert [t.name for t in mixer.audible([a, b, c])] == ["a", "b", "c"]
    muted = mixer.MixTrack(a.path, name="a", mute=True)
    assert [t.name for t in mixer.audible([muted, b, c])] == ["b", "c"]
    soloed = mixer.MixTrack(b.path, name="b", solo=True)
    assert [t.name for t in mixer.audible([a, soloed, c])] == ["b"]
    # A track that is both muted and soloed stays silent and does not silence the others.
    both = mixer.MixTrack(b.path, name="b", solo=True, mute=True)
    assert [t.name for t in mixer.audible([a, both, c])] == ["a", "c"]


def test_everything_muted_is_an_error_unless_a_duration_is_given(tmp_path: Path) -> None:
    track = mixer.MixTrack(stem(tmp_path, "a.wav", sine()), mute=True)
    with pytest.raises(AudioError, match="Nothing to render"):
        mixer.render([track], mixer.MasterBus(), options())
    out = mixer.render([track], mixer.MasterBus(), options(duration_seconds=0.5))
    assert out.shape == (2, SR // 2)
    assert not out.any()


def test_tracks_at_other_sample_rates_are_converted(tmp_path: Path) -> None:
    track = stem(tmp_path, "a.wav", impulse(1.0, 0.5, sample_rate=44_100), sample_rate=44_100)
    out = mixer.render([mixer.MixTrack(track)], mixer.MasterBus(), options(sample_rate=48_000))
    assert abs(out.shape[1] - 48_000) <= 1
    # Same moment in time, whatever the sample rate.
    peak = int(np.argmax(np.abs(out[0])))
    assert peak == pytest.approx(24_000, abs=2)


def test_multichannel_tracks_are_downmixed(tmp_path: Path) -> None:
    track = stem(tmp_path, "a.wav", noise(0.5, channels=6))
    out = mixer.render([mixer.MixTrack(track)], mixer.MasterBus(), options())
    assert out.shape[0] == 2


def test_mono_render(tmp_path: Path) -> None:
    track = stem(tmp_path, "a.wav", sine(channels=2))
    out = mixer.render([mixer.MixTrack(track)], mixer.MasterBus(), options(channels=1))
    assert out.shape[0] == 1


def test_track_chain_and_master_bus_are_applied(tmp_path: Path) -> None:
    track = stem(tmp_path, "a.wav", sine(amplitude=0.25, channels=2))
    gained = mixer.MixTrack(track, effects=parse_chain([{"type": "gain", "gain_db": 6.0}]))
    master = mixer.MasterBus(
        gain_db=6.0, effects=parse_chain([{"type": "limiter", "ceiling_db": -3.0}])
    )
    out = mixer.render([gained], master, options())
    assert level_db(out) == pytest.approx(-3.0, abs=0.05)
    plain = mixer.render([mixer.MixTrack(track, gain_db=-6.0)], mixer.MasterBus(), options())
    assert level_db(plain) == pytest.approx(level_db(sine(amplitude=0.25)) - 6.0, abs=0.01)


def test_tail_lets_reverb_ring_out(tmp_path: Path) -> None:
    track = mixer.MixTrack(
        stem(tmp_path, "a.wav", noise(0.5, amplitude=0.3)),
        effects=parse_chain([{"type": "reverb", "room_size": 0.9, "wet_level": 0.6}]),
    )
    out = mixer.render([track], mixer.MasterBus(), options(tail_seconds=1.0))
    assert out.shape[1] == int(1.5 * SR)
    assert np.abs(out[:, int(0.7 * SR) :]).max() > 1e-3


def test_a_window_matches_the_same_region_of_the_full_render(tmp_path: Path) -> None:
    tracks = [
        mixer.MixTrack(stem(tmp_path, "a.wav", noise(3.0, amplitude=0.3))),
        mixer.MixTrack(stem(tmp_path, "b.wav", sine(220.0, 2.0)), start_offset_seconds=0.5),
    ]
    master = mixer.MasterBus(
        effects=parse_chain([{"type": "compressor", "threshold_db": -20, "ratio": 4}])
    )
    full = mixer.render(tracks, master, options())
    window = mixer.render(tracks, master, options(start_seconds=1.0, duration_seconds=1.0))
    np.testing.assert_array_equal(window, full[:, SR : 2 * SR])


def test_rendering_is_deterministic(tmp_path: Path) -> None:
    chain = parse_chain(
        [
            {"type": "eq", "bands": [{"frequency_hz": 300, "gain_db": -3}]},
            {"type": "compressor"},
            {"type": "saturation"},
            {"type": "reverb"},
        ]
    )
    tracks = [
        mixer.MixTrack(stem(tmp_path, "a.wav", noise(2.0, seed=1)), effects=chain, pan=-0.4),
        mixer.MixTrack(
            stem(tmp_path, "b.wav", sine(330.0, 2.0), sample_rate=44_100),
            start_offset_seconds=0.1,
            pan=0.4,
        ),
    ]
    master = mixer.MasterBus(effects=parse_chain([{"type": "limiter"}]))
    digests = set()
    for index in range(2):
        out = mixer.render(tracks, master, options(tail_seconds=0.5))
        path = tmp_path / f"render-{index}.wav"
        io.write(path, out, SR, bit_depth=16)
        digests.add(hashlib.sha256(path.read_bytes()).hexdigest())
    assert len(digests) == 1


def test_originals_are_never_modified(tmp_path: Path) -> None:
    path = stem(tmp_path, "a.wav", noise(1.0))
    before = path.read_bytes()
    track = mixer.MixTrack(path, effects=parse_chain([{"type": "gain", "gain_db": 12}]))
    mixer.render([track], mixer.MasterBus(), options())
    assert path.read_bytes() == before


def test_invalid_render_options() -> None:
    with pytest.raises(AudioError):
        mixer.render([], mixer.MasterBus(), options(channels=6, duration_seconds=1.0))
    with pytest.raises(AudioError):
        mixer.render([], mixer.MasterBus(), options(start_seconds=-1.0, duration_seconds=1.0))
