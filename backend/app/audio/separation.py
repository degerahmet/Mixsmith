"""Splits audio into vocals and instrumental with a local model, in a separate process.

The model (backend/separator/model.json) runs through python-audio-separator in an
environment of its own, because the two sets of dependencies conflict. It is optional:
``problem()`` says what is missing, and scripts/setup_vocals.py installs it. Nothing here
downloads anything.

The model only estimates the vocals. The instrumental is the source minus that estimate, at
the source's own sample rate, so both together always give back the source.
"""

import contextlib
import json
import logging
import os
import subprocess
import tempfile
import time
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path

import numpy as np
from pydantic import BaseModel

from app.audio import dsp, io
from app.audio.types import AudioBuffer, AudioError
from app.core.config import settings

logger = logging.getLogger(__name__)

SEPARATOR_DIR = Path(__file__).resolve().parents[2] / "separator"
WORKER = SEPARATOR_DIR / "worker.py"
MODEL_RATE = 44_100
# The whole file is held in memory several times over.
MAX_SECONDS = 20 * 60
_ERROR_TAIL = 4000
_STALLED_SECONDS = 120


class SeparationUnavailableError(AudioError):
    """The optional environment or the model is not installed."""


class ModelFile(BaseModel):
    name: str
    url: str
    sha256: str
    size: int


class ModelInfo(BaseModel):
    name: str
    license: str
    source: str
    weights: str
    files: list[ModelFile]


@lru_cache
def model_info() -> ModelInfo:
    return ModelInfo.model_validate_json((SEPARATOR_DIR / "model.json").read_text("utf-8"))


def environment_python() -> Path:
    if os.name != "nt":
        return settings.separator_venv / "bin/python"
    # A virtual environment has Scripts/, and the whole Python of the desktop app does not.
    whole = settings.separator_venv / "python.exe"
    return whole if whole.is_file() else settings.separator_venv / "Scripts/python.exe"


def setup_command() -> str:
    """What to run to install what is missing. Docker needs two steps, one at a time."""
    compose = settings.compose_command
    if not compose:
        return "python3 scripts/setup_vocals.py"
    if not environment_python().is_file():
        return f"echo WITH_VOCALS=true >> .env && {compose} up --build -d"
    return f"{compose} exec backend python -m separator.download_model"


def downloading() -> bool:
    """True while the setup writes the model. A part file left by a crash stops counting."""
    for file in model_info().files:
        partial = settings.separation_models_dir / f"{file.name}.partial"
        with contextlib.suppress(OSError):
            if time.time() - partial.stat().st_mtime < _STALLED_SECONDS:
                return True
    return False


def problem() -> str | None:
    """Why separation cannot run on this machine, or None if it can.

    The setup script checks the hashes of the files; here their sizes are enough to notice
    an interrupted or foreign file.
    """
    if not environment_python().is_file():
        return "Vocal separation is not installed"
    for file in model_info().files:
        path = settings.separation_models_dir / file.name
        if not path.is_file() or path.stat().st_size != file.size:
            if downloading():
                return "The vocal separation model is still being downloaded"
            return "The vocal separation model is not downloaded"
    return None


def _command(source: Path, target: Path) -> list[str]:
    return [
        str(environment_python()),
        "-I",
        str(WORKER),
        "--models",
        str(settings.separation_models_dir),
        "--model",
        model_info().weights,
        "--input",
        str(source),
        "--output",
        str(target),
        "--parent",
        str(os.getpid()),
    ]


def _failure(code: int, log: str) -> str:
    text = log.lower()
    if code == -9 or "out of memory" in text or "memoryerror" in text:
        return (
            "There was not enough memory to separate the vocals. Close other apps and local "
            "AI models, then try again."
        )
    lines = [line.strip() for line in log.splitlines() if line.strip()]
    return f"Vocal separation failed: {lines[-1][:300] if lines else f'exit code {code}'}"


def separate(
    audio: AudioBuffer,
    sample_rate: int,
    *,
    on_progress: Callable[[float], None],
    on_start: Callable[["subprocess.Popen[str]"], None],
) -> tuple[AudioBuffer, AudioBuffer]:
    """Return ``(vocals, instrumental)`` with the length and sample rate of ``audio``.

    Mono stays mono, and more than two channels are folded down to stereo first.
    ``on_start`` gets the process, so the caller can kill it to cancel.
    """
    missing = problem()
    if missing:
        raise SeparationUnavailableError(f"{missing}. Run: {setup_command()}")
    if audio.shape[1] > MAX_SECONDS * sample_rate:
        raise AudioError(f"Only files up to {MAX_SECONDS // 60} minutes can be separated")
    if audio.shape[0] > 2:
        audio = dsp.to_channels(audio, 2)
    with tempfile.TemporaryDirectory(prefix="mixsmith-separation-") as folder:
        source, target = Path(folder, "source.wav"), Path(folder, "vocals.wav")
        stereo = dsp.resample(dsp.to_channels(audio, 2), sample_rate, MODEL_RATE)
        io.write(source, stereo, MODEL_RATE, bit_depth=32)
        del stereo
        _run(_command(source, target), Path(folder), on_progress, on_start)
        estimate, rate = io.load(target)
    vocals = dsp.resample(dsp.to_channels(estimate, audio.shape[0]), rate, sample_rate)
    # Resampling there and back can be off by a few samples at the end.
    frames = audio.shape[1]
    vocals = vocals[:, :frames]
    if vocals.shape[1] < frames:
        vocals = np.pad(vocals, ((0, 0), (0, frames - vocals.shape[1])))
    return vocals, audio - vocals


def _run(
    command: list[str],
    folder: Path,
    on_progress: Callable[[float], None],
    on_start: Callable[["subprocess.Popen[str]"], None],
) -> None:
    log = folder / "worker.log"
    with log.open("w") as errors:
        # stdin stays open: the worker ends itself when this process dies.
        process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=errors,
            cwd=folder,
            text=True,
            encoding="utf-8",
        )
        try:
            on_start(process)
            assert process.stdout is not None
            for line in process.stdout:
                with contextlib.suppress(ValueError):
                    event = json.loads(line)
                    if event.get("stage") == "separating":
                        on_progress(float(event["progress"]))
            code = process.wait()
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            for pipe in (process.stdin, process.stdout):
                if pipe is not None:
                    pipe.close()
    if code != 0:
        text = log.read_text("utf-8", errors="replace")[-_ERROR_TAIL:]
        logger.warning("Vocal separation ended with exit code %s:\n%s", code, text)
        raise AudioError(_failure(code, text))
