"""Decoding, probing, validation, and writing of audio files."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from app.audio import io
from app.audio.types import AudioError
from tests.audio_signals import SR, noise, sine, write_file


@pytest.mark.parametrize(
    ("name", "fmt", "bit_depth"),
    [("a.wav", "wav", 24), ("a.flac", "flac", 16), ("a.aiff", "aiff", 16), ("a.aif", "aiff", 16)],
)
def test_probe_and_load_lossless_formats(
    tmp_path: Path, name: str, fmt: str, bit_depth: int
) -> None:
    source = sine(440, 0.5, channels=2)
    path = write_file(tmp_path / name, source)
    info = io.probe(path)
    assert info.format == fmt
    assert info.sample_rate == SR
    assert info.channels == 2
    assert info.frames == source.shape[1]
    assert info.duration_seconds == pytest.approx(0.5)
    assert info.bit_depth == bit_depth

    audio, rate = io.load(path)
    assert rate == SR
    assert audio.dtype == np.float32
    assert audio.shape == source.shape
    # Lossless within the quantization step of the file's bit depth.
    assert np.max(np.abs(audio - source)) < 2.0 / 2**bit_depth * 2


def test_probe_and_load_mp3(tmp_path: Path) -> None:
    path = write_file(tmp_path / "a.mp3", sine(440, 1.0, sample_rate=44_100), sample_rate=44_100)
    info = io.probe(path)
    assert info.format == "mp3"
    assert info.bit_depth is None
    assert info.sample_rate == 44_100
    audio, rate = io.load(path)
    assert rate == 44_100
    assert audio.shape[0] == 1
    assert abs(audio.shape[1] - 44_100) < 2_000


def test_float_wav_reports_32_bits(tmp_path: Path) -> None:
    path = write_file(tmp_path / "f.wav", sine(), subtype="FLOAT")
    assert io.probe(path).bit_depth == 32


def test_unsupported_extension_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "a.ogg"
    sf.write(str(path), sine().T, SR, format="OGG", subtype="VORBIS")
    with pytest.raises(AudioError, match="Unsupported file type"):
        io.probe(path)


def test_extension_must_match_contents(tmp_path: Path) -> None:
    path = write_file(tmp_path / "really-wav.flac", sine(), container="WAV", subtype="PCM_16")
    with pytest.raises(AudioError, match="contains WAV audio"):
        io.probe(path)


def test_garbage_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "broken.wav"
    path.write_bytes(b"RIFF this is not audio at all" * 10)
    with pytest.raises(AudioError, match="not a readable WAV"):
        io.probe(path)


def test_sample_rate_outside_range_is_rejected(tmp_path: Path) -> None:
    path = write_file(tmp_path / "low.wav", sine(100, 0.5, sample_rate=4_000), sample_rate=4_000)
    with pytest.raises(AudioError, match="Sample rate 4000 Hz"):
        io.probe(path)


def test_too_many_channels_is_rejected(tmp_path: Path) -> None:
    path = write_file(tmp_path / "wide.wav", noise(0.1, channels=10), subtype="PCM_16")
    with pytest.raises(AudioError, match="10 channels"):
        io.probe(path)


def test_empty_file_is_rejected(tmp_path: Path) -> None:
    path = write_file(tmp_path / "empty.wav", np.zeros((1, 0), dtype=np.float32))
    with pytest.raises(AudioError):
        io.probe(path)


@pytest.mark.parametrize(
    ("fmt", "bits", "subtype"),
    [("wav", 24, "PCM_24"), ("wav", 32, "FLOAT"), ("flac", 32, "PCM_24"), ("aiff", 16, "PCM_16")],
)
def test_write_formats_and_bit_depths(tmp_path: Path, fmt: str, bits: int, subtype: str) -> None:
    path = tmp_path / f"out.{fmt}"
    io.write(path, sine(channels=2), SR, file_format=fmt, bit_depth=bits)  # type: ignore[arg-type]
    info = sf.info(str(path))
    assert info.subtype == subtype
    assert info.channels == 2
    # Written atomically: no temporary file is left behind.
    assert [p.name for p in tmp_path.iterdir()] == [path.name]


def test_16_bit_dither_is_deterministic(tmp_path: Path) -> None:
    audio = sine(amplitude=0.001)
    io.write(tmp_path / "a.wav", audio, SR, bit_depth=16)
    io.write(tmp_path / "b.wav", audio, SR, bit_depth=16)
    assert (tmp_path / "a.wav").read_bytes() == (tmp_path / "b.wav").read_bytes()


def test_integer_formats_clip_overs_instead_of_wrapping(tmp_path: Path) -> None:
    path = tmp_path / "hot.wav"
    io.write(path, sine(amplitude=1.5), SR, bit_depth=24)
    audio, _ = io.load(path)
    assert audio.max() <= 1.0
    assert audio.min() >= -1.0
    assert audio.max() > 0.99


@pytest.mark.skipif(io.ffmpeg_path() is None, reason="FFmpeg is not installed")
def test_ffmpeg_decoder_matches_libsndfile(tmp_path: Path) -> None:
    path = write_file(tmp_path / "a.flac", sine(440, 0.5, channels=2))
    direct, _ = io.load(path)
    via_ffmpeg = io._load_ffmpeg(path)
    assert via_ffmpeg is not None
    audio, rate = via_ffmpeg
    assert rate == SR
    np.testing.assert_allclose(audio, direct, atol=1e-6)


def test_two_writers_of_one_file_do_not_disturb_each_other(tmp_path: Path) -> None:
    # Two browser tabs can ask for the same cached playback copy at once.
    path = tmp_path / "same.flac"
    audio = sine(440, 2.0, channels=2)
    with ThreadPoolExecutor(max_workers=6) as pool:
        for job in [pool.submit(io.write, path, audio, SR, file_format="flac") for _ in range(12)]:
            job.result()
    loaded, _ = io.load(path)
    np.testing.assert_allclose(loaded, audio, atol=1e-6)
    assert list(tmp_path.iterdir()) == [path]
