"""Start times in Broadcast WAV files, which some programs write when they export stems."""

import struct
from pathlib import Path

_MAX_CHUNKS = 64


def start_seconds(path: Path) -> float | None:
    """Seconds since midnight of the first sample, or None without a ``bext`` chunk."""
    with path.open("rb") as file:
        if file.read(4) not in (b"RIFF", b"RF64"):
            return None
        file.seek(8)
        if file.read(4) != b"WAVE":
            return None
        reference: int | None = None
        rate: int | None = None
        for _ in range(_MAX_CHUNKS):
            header = file.read(8)
            if len(header) < 8:
                break
            name, size = struct.unpack("<4sI", header)
            body = file.tell()
            if name == b"bext" and size >= 346:
                file.seek(body + 338)
                (reference,) = struct.unpack("<Q", file.read(8))
            elif name == b"fmt " and size >= 16:
                rate = struct.unpack("<HHI", file.read(8))[2]
            if reference is not None and rate:
                return reference / rate
            file.seek(body + size + (size & 1))
    return None
