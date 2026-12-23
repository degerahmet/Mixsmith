"""Reading, probing, and writing audio files.

Decoding tries libsndfile (via soundfile) first, which reads WAV, FLAC, AIFF, and MP3
sample-accurately. If that fails, Pedalboard's reader is tried, then FFmpeg when it is
installed. FFmpeg always runs with an argument list, never through a shell.
"""

import json
import shutil
import subprocess
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal

import numpy as np
import soundfile as sf
from pedalboard.io import AudioFile
from pydantic import BaseModel

from app.audio.types import AudioBuffer, AudioError, as_buffer

AudioFormat = Literal["wav", "flac", "mp3", "aiff"]
WriteFormat = Literal["wav", "flac", "aiff"]
WriteBitDepth = Literal[16, 24, 32]

# File extensions accepted on import, and the format each one means.
EXTENSIONS: dict[str, AudioFormat] = {
    ".wav": "wav",
    ".wave": "wav",
    ".flac": "flac",
    ".mp3": "mp3",
    ".aif": "aiff",
    ".aiff": "aiff",
    ".aifc": "aiff",
}

# libsndfile container names for each format.
_SF_FORMATS: dict[str, AudioFormat] = {
    "WAV": "wav",
    "WAVEX": "wav",
    "RF64": "wav",
    "W64": "wav",
    "FLAC": "flac",
    "MP3": "mp3",
    "AIFF": "aiff",
}

_SUBTYPE_BIT_DEPTH = {
    "PCM_S8": 8,
    "PCM_U8": 8,
    "PCM_16": 16,
    "PCM_24": 24,
    "PCM_32": 32,
    "FLOAT": 32,
    "DOUBLE": 64,
}

MIN_SAMPLE_RATE = 8_000
MAX_SAMPLE_RATE = 384_000
MAX_CHANNELS = 8
MAX_DURATION_SECONDS = 4 * 60 * 60

FFMPEG_TIMEOUT_SECONDS = 600


class AudioInfo(BaseModel):
    """What a file contains, read from its header without decoding all of it."""

    format: AudioFormat
    codec: str
    sample_rate: int
    channels: int
    frames: int
    duration_seconds: float
    # None for lossy formats such as MP3, which have no fixed bit depth.
    bit_depth: int | None


def format_for(path: Path) -> AudioFormat:
    """The audio format a file name claims, or AudioError if it is not supported."""
    fmt = EXTENSIONS.get(path.suffix.lower())
    if fmt is None:
        supported = ", ".join(sorted(EXTENSIONS))
        raise AudioError(f"Unsupported file type {path.suffix or '(none)'!r}. Use {supported}")
    return fmt


def ffmpeg_path() -> str | None:
    return shutil.which("ffmpeg")


def probe(path: Path) -> AudioInfo:
    """Read format, sample rate, channels, and length. Raises AudioError if unreadable."""
    expected = format_for(path)
    info = _probe_soundfile(path) or _probe_pedalboard(path) or _probe_ffmpeg(path)
    if info is None:
        raise AudioError(f"{path.name} is not a readable {expected.upper()} file")
    if info.format != expected:
        raise AudioError(
            f"{path.name} has a .{path.suffix.lstrip('.')} extension "
            f"but contains {info.format.upper()} audio"
        )
    validate(info)
    return info


def validate(info: AudioInfo) -> None:
    """Reject audio Mixsmith cannot mix: odd sample rates, too many channels, or empty."""
    if not MIN_SAMPLE_RATE <= info.sample_rate <= MAX_SAMPLE_RATE:
        raise AudioError(
            f"Sample rate {info.sample_rate} Hz is outside {MIN_SAMPLE_RATE}-{MAX_SAMPLE_RATE} Hz"
        )
    if not 1 <= info.channels <= MAX_CHANNELS:
        raise AudioError(f"{info.channels} channels is not supported (1-{MAX_CHANNELS})")
    if info.frames <= 0:
        raise AudioError("The file contains no audio")
    if info.duration_seconds > MAX_DURATION_SECONDS:
        raise AudioError("The file is longer than 4 hours")


def load(path: Path) -> tuple[AudioBuffer, int]:
    """Decode a whole file to float32 ``(channels, frames)`` and its sample rate."""
    format_for(path)
    errors: list[str] = []
    for decoder in (_load_soundfile, _load_pedalboard, _load_ffmpeg):
        try:
            result = decoder(path)
        except Exception as exc:  # each decoder fails in its own way
            errors.append(f"{decoder.__name__}: {exc}")
            continue
        if result is not None:
            return result
    raise AudioError(f"Could not decode {path.name}: {'; '.join(errors) or 'no decoder'}")


def write(
    path: Path,
    audio: AudioBuffer,
    sample_rate: int,
    *,
    file_format: WriteFormat = "wav",
    bit_depth: WriteBitDepth = 24,
    dither: bool = True,
    tags: Mapping[str, str] | None = None,
) -> None:
    """Write audio atomically. 16-bit output gets seeded TPDF dither, so it stays repeatable.

    FLAC has no 32-bit float mode, so FLAC at 32 bits is written as 24-bit. ``tags`` may set
    libsndfile's text fields, such as ``title`` and ``artist``.
    """
    buffer = as_buffer(audio)
    if file_format == "flac" and bit_depth == 32:
        bit_depth = 24
    subtype = {16: "PCM_16", 24: "PCM_24", 32: "FLOAT"}[bit_depth]
    if bit_depth == 16 and dither:
        buffer = tpdf_dither(buffer, bits=16)
    if bit_depth != 32:
        # Integer formats cannot hold overs; clip rather than wrap around.
        buffer = np.clip(buffer, -1.0, 1.0)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Unique, because two requests can make the same cached file at the same time.
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    sf_format = {"wav": "WAV", "flac": "FLAC", "aiff": "AIFF"}[file_format]
    try:
        _write_file(tmp, buffer, sample_rate, sf_format, subtype, tags)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def mp3_supported() -> bool:
    """True if this libsndfile build can encode MP3."""
    return "MP3" in sf.available_formats()


def write_mp3(
    path: Path, audio: AudioBuffer, sample_rate: int, *, tags: Mapping[str, str] | None = None
) -> None:
    """Encode an MP3 at the encoder's best constant bit rate, atomically."""
    if not mp3_supported():
        raise AudioError("This installation cannot write MP3 files. Use WAV or FLAC.")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        _write_file(
            tmp,
            np.clip(as_buffer(audio), -1.0, 1.0),
            sample_rate,
            "MP3",
            "MPEG_LAYER_III",
            tags,
            compression_level=0.0,
            bitrate_mode="CONSTANT",
        )
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def _write_file(
    path: Path,
    audio: AudioBuffer,
    sample_rate: int,
    file_format: str,
    subtype: str,
    tags: Mapping[str, str] | None,
    **encoder: Any,
) -> None:
    with sf.SoundFile(
        str(path),
        "w",
        samplerate=sample_rate,
        channels=audio.shape[0],
        format=file_format,
        subtype=subtype,
        **encoder,
    ) as out:
        for name, value in (tags or {}).items():
            setattr(out, name, value)
        out.write(audio.T)


def tpdf_dither(audio: AudioBuffer, *, bits: int, seed: int = 0) -> AudioBuffer:
    """Add triangular dither of one LSB at ``bits``. The fixed seed keeps renders identical."""
    rng = np.random.default_rng(seed)
    lsb = 1.0 / (2 ** (bits - 1))
    noise = (rng.random(audio.shape) - rng.random(audio.shape)) * lsb
    return as_buffer(audio + noise)


# Decoders. Each returns None (or raises) when it cannot handle the file.


def _probe_soundfile(path: Path) -> AudioInfo | None:
    try:
        info = sf.info(str(path))
    except Exception:
        return None
    fmt = _SF_FORMATS.get(info.format)
    if fmt is None:
        return None
    frames = int(info.frames)
    return AudioInfo(
        format=fmt,
        codec=str(info.subtype),
        sample_rate=int(info.samplerate),
        channels=int(info.channels),
        frames=frames,
        duration_seconds=frames / info.samplerate if info.samplerate else 0.0,
        bit_depth=_SUBTYPE_BIT_DEPTH.get(info.subtype),
    )


def _probe_pedalboard(path: Path) -> AudioInfo | None:
    try:
        with AudioFile(str(path)) as f:
            sample_rate = int(f.samplerate)
            channels = int(f.num_channels)
            frames = int(f.frames)
            dtype = str(f.file_dtype)
    except Exception:
        return None
    fmt = EXTENSIONS[path.suffix.lower()]
    bit_depth = {"int8": 8, "int16": 16, "int24": 24, "int32": 32}.get(dtype)
    if fmt == "mp3":
        bit_depth = None
    elif dtype == "float32":
        bit_depth = 32
    return AudioInfo(
        format=fmt,
        codec=dtype,
        sample_rate=sample_rate,
        channels=channels,
        frames=frames,
        duration_seconds=frames / sample_rate if sample_rate else 0.0,
        bit_depth=bit_depth,
    )


def _ffprobe(path: Path) -> dict[str, Any] | None:
    ffprobe = shutil.which("ffprobe")
    if ffprobe is None:
        return None
    result = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-show_entries",
            "stream=codec_name,sample_rate,channels,bits_per_raw_sample,duration:format=format_name",
            "-of",
            "json",
            str(path.resolve()),
        ],
        capture_output=True,
        timeout=FFMPEG_TIMEOUT_SECONDS,
        check=False,
    )
    if result.returncode != 0:
        return None
    data: dict[str, Any] = json.loads(result.stdout or b"{}")
    streams = data.get("streams") or []
    if not streams:
        return None
    stream: dict[str, Any] = streams[0]
    stream["format_name"] = (data.get("format") or {}).get("format_name", "")
    return stream


def _probe_ffmpeg(path: Path) -> AudioInfo | None:
    stream = _ffprobe(path)
    if stream is None:
        return None
    names = str(stream.get("format_name", "")).split(",")
    fmt: AudioFormat | None = next(
        (EXTENSIONS[f".{name}"] for name in names if f".{name}" in EXTENSIONS), None
    )
    if fmt is None:
        return None
    sample_rate = int(stream.get("sample_rate") or 0)
    duration = float(stream.get("duration") or 0.0)
    bits = stream.get("bits_per_raw_sample")
    return AudioInfo(
        format=fmt,
        codec=str(stream.get("codec_name", "unknown")),
        sample_rate=sample_rate,
        channels=int(stream.get("channels") or 0),
        frames=round(duration * sample_rate),
        duration_seconds=duration,
        bit_depth=int(bits) if bits and fmt != "mp3" else None,
    )


def _load_soundfile(path: Path) -> tuple[AudioBuffer, int] | None:
    data, sample_rate = sf.read(str(path), dtype="float32", always_2d=True)
    return as_buffer(np.asarray(data).T), int(sample_rate)


def _load_pedalboard(path: Path) -> tuple[AudioBuffer, int] | None:
    with AudioFile(str(path)) as f:
        data = f.read(f.frames)
        sample_rate = int(f.samplerate)
    return as_buffer(data), sample_rate


def _load_ffmpeg(path: Path) -> tuple[AudioBuffer, int] | None:
    ffmpeg = ffmpeg_path()
    stream = _ffprobe(path)
    if ffmpeg is None or stream is None:
        return None
    channels = int(stream.get("channels") or 0)
    sample_rate = int(stream.get("sample_rate") or 0)
    if channels <= 0 or sample_rate <= 0:
        return None
    result = subprocess.run(
        [
            ffmpeg,
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(path.resolve()),
            "-f",
            "f32le",
            "-acodec",
            "pcm_f32le",
            "-",
        ],
        capture_output=True,
        timeout=FFMPEG_TIMEOUT_SECONDS,
        check=False,
    )
    if result.returncode != 0:
        raise AudioError(result.stderr.decode(errors="replace").strip() or "ffmpeg failed")
    samples = np.frombuffer(result.stdout, dtype="<f4")
    usable = samples.size - samples.size % channels
    return as_buffer(samples[:usable].reshape(-1, channels).T), sample_rate
