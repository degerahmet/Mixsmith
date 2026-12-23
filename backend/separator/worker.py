"""Separates the vocals of one file. Runs in backend/.venv-separator, never in the backend.

    python worker.py --models <folder> --model <file> \
        --input mix.wav --output vocals.wav --parent <pid>

The backend (app/services/separations.py) starts one process per job, so the model's memory
is returned when the job ends and cancelling is a kill. The input is a 44.1 kHz stereo float
WAV and the output has exactly the same shape. Progress goes to stdout as one JSON object
per line; everything the libraries print goes to stderr.

Everything here is offline: the model files must already be in the folder, and opening a
network connection is refused.
"""

import argparse
import json
import os
import socket
import sys
import threading
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

SAMPLE_RATE = 44_100
# Peak of what the model sees. audio-separator turns down anything above full scale, stems
# included, so the headroom keeps the vocals at their true level.
WORKING_PEAK = 0.5
# Overlapping windows per chunk. The model's own configuration says 1, which leaves seams.
OVERLAP = 2
OTHER_MODELS = (
    "demucs_download_list",
    "vr_download_list",
    "mdx_download_list",
    "mdx_download_vip_list",
    "mdx23c_download_list",
    "mdx23c_download_vip_list",
    "roformer_download_list",
)


def refuse_network() -> None:
    def refuse(*_args: Any, **_kwargs: Any) -> Any:
        raise OSError("Vocal separation does not use the network")

    socket.socket.connect = refuse  # type: ignore[method-assign]
    socket.socket.connect_ex = refuse  # type: ignore[method-assign]


def exit_with_parent(parent: int) -> None:
    """End when the backend does: it holds the other end of stdin and never writes to it.

    Not on Windows. There, a thread that waits for stdin blocks every library that looks at
    stdin while it loads, so this waits for the end of the backend's process instead.
    """

    def wait() -> None:
        if sys.platform == "win32":
            import ctypes

            synchronize, forever = 0x00100000, 0xFFFFFFFF
            kernel = ctypes.WinDLL("kernel32")
            kernel.OpenProcess.restype = ctypes.c_void_p
            kernel.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_ulong)
            handle = kernel.OpenProcess(synchronize, False, parent)
            if handle:
                kernel.WaitForSingleObject(handle, forever)
        else:
            while os.read(0, 1):
                pass
        os._exit(1)

    threading.Thread(target=wait, daemon=True).start()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--models", type=Path, required=True)
    parser.add_argument("--model", required=True, help="file name of the weights")
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--parent", type=int, required=True, help="process id of the backend")
    options = parser.parse_args()

    events = os.fdopen(os.dup(1), "w", buffering=1)
    os.dup2(2, 1)

    def emit(**event: Any) -> None:
        events.write(json.dumps(event) + "\n")

    exit_with_parent(options.parent)
    refuse_network()
    # Operations that Apple's GPU backend lacks run on the CPU instead of failing.
    os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")

    emit(stage="loading")
    import numpy as np
    import soundfile as sf
    from audio_separator.separator import Separator
    from audio_separator.separator.architectures import mdxc_separator

    class OfflineSeparator(Separator):  # type: ignore[misc]
        def check_ffmpeg_installed(self) -> None:
            """FFmpeg is only needed for files, and audio is passed in memory."""

    class Progress:
        """Stands in for tqdm around the model's chunks."""

        def __init__(self, chunks: Iterable[Any]) -> None:
            self.chunks = list(chunks)

        def __iter__(self) -> Iterator[Any]:
            for index, chunk in enumerate(self.chunks):
                emit(stage="separating", progress=index / len(self.chunks))
                yield chunk

    mdxc_separator.tqdm = Progress

    audio, rate = sf.read(str(options.input), dtype="float32", always_2d=True)
    if rate != SAMPLE_RATE or audio.shape[1] != 2:
        raise SystemExit("The input must be 44.1 kHz stereo")
    peak = float(np.abs(audio).max()) if audio.size else 0.0
    if peak == 0.0:
        sf.write(str(options.output), audio, rate, format="WAV", subtype="FLOAT")
        emit(stage="done", device="none")
        return

    # audio-separator downloads this list of other models unless it exists. Ours is built in.
    index = options.models / "download_checks.json"
    if not index.exists():
        index.write_text(json.dumps({name: {} for name in OTHER_MODELS}))

    separator = OfflineSeparator(
        model_file_dir=str(options.models),
        output_dir=str(options.output.parent),
        sample_rate=SAMPLE_RATE,
        normalization_threshold=1.0,
        mdxc_params={
            "segment_size": 256,
            "override_model_segment_size": False,
            "batch_size": 1,
            "overlap": OVERLAP,
            "pitch_shift": 0,
        },
    )
    separator.load_model(options.model)
    scale = WORKING_PEAK / peak
    # Not Separator.separate_numpy: it imports every model family, and this environment only
    # holds what the RoFormer family needs.
    model = separator.model_instance
    stems = {
        name.lower(): stem
        for name, stem in model.separate(audio * scale, return_numpy=True).items()
    }
    vocals = stems["vocals"]
    if vocals.shape != audio.shape:
        raise SystemExit(f"The model returned {vocals.shape} for {audio.shape}")
    sf.write(str(options.output), vocals / scale, rate, format="WAV", subtype="FLOAT")
    emit(stage="done", device=str(separator.torch_device))


if __name__ == "__main__":
    main()
