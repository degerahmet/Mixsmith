"""The whole audio path on the demo song, checked with measurements Mixsmith did not make."""

import hashlib
from pathlib import Path

import numpy as np
import pytest
from scipy.signal import resample_poly

from app import evaluation
from app.audio import analysis, io
from tests.audio_signals import silence, sine, write_file

needs_ffmpeg = pytest.mark.skipif(io.ffmpeg_path() is None, reason="FFmpeg is not installed")


@pytest.fixture(scope="module")
def demo(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    return evaluation.render_demo(tmp_path_factory.mktemp("demo"))


@needs_ffmpeg
def test_loudness_and_true_peak_agree_with_ffmpeg(demo: tuple[Path, Path]) -> None:
    """EBU Tech 3341 allows 0.1 LU for loudness; FFmpeg prints one decimal, so 0.15. True
    peak meters may differ by 0.4 dB because of their oversampling filters."""
    for path in demo:
        own = analysis.analyze(*io.load(path))
        other = evaluation.measure_with_ffmpeg(path)
        assert other is not None
        assert own.loudness.integrated_lufs == pytest.approx(other.integrated_lufs, abs=0.15)
        assert own.levels.true_peak_dbtp == pytest.approx(other.true_peak_dbtp, abs=0.4)


def test_the_master_stays_under_its_ceiling(demo: tuple[Path, Path]) -> None:
    audio, _ = io.load(demo[1])
    oversampled = resample_poly(audio.astype(np.float64), 8, 1, axis=1)
    peak = 20 * np.log10(np.max(np.abs(oversampled)))
    # 0.1 dB for the difference between this filter and the limiter's.
    assert peak <= -1.0 + 0.1


def test_the_demo_renders_the_same_every_time(demo: tuple[Path, Path], tmp_path: Path) -> None:
    again = evaluation.render_demo(tmp_path)
    for first, second in zip(demo, again, strict=True):
        assert np.array_equal(io.load(first)[0], io.load(second)[0])


def test_report_and_matched_listening_files(demo: tuple[Path, Path], tmp_path: Path) -> None:
    before = [hashlib.sha256(path.read_bytes()).hexdigest() for path in demo]
    report = evaluation.evaluate(*demo, tmp_path / "out", swap=True).read_text()
    assert "| Integrated loudness |" in report
    assert "better" in report  # Only to say that numbers do not decide it.
    assert (tmp_path / "out" / "key.txt").read_text() == "Y is before\nX is after\n"
    assert "Fill in this sheet" in (tmp_path / "out" / "listening-sheet.md").read_text()
    loudness = [
        analysis.analyze(*io.load(tmp_path / "out" / name)).loudness.integrated_lufs
        for name in ("X.wav", "Y.wav")
    ]
    assert loudness[0] == pytest.approx(loudness[1], abs=0.05)
    assert before == [hashlib.sha256(path.read_bytes()).hexdigest() for path in demo]


def test_silence_is_reported_not_matched(tmp_path: Path) -> None:
    quiet = write_file(tmp_path / "quiet.wav", silence(2.0))
    tone = write_file(tmp_path / "tone.wav", sine(440, 2.0))
    report = evaluation.evaluate(quiet, tone, tmp_path / "out").read_text()
    assert "not measurable" in report
    assert not (tmp_path / "out" / "X.wav").exists()
