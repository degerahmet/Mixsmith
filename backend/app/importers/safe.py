"""Bounded reading of untrusted archives and XML."""

import gzip
import lzma
import re
import stat
import xml.etree.ElementTree as ET
import zipfile
import zlib
from collections.abc import Generator
from pathlib import Path, PurePosixPath
from typing import Any
from xml.parsers import expat

from app.audio import io
from app.importers.model import ProjectImportError

_CHUNK = 1 << 20
MAX_ARCHIVE_FILES = 2_000
# Only silence compresses this well, so other files that do are a trap.
MAX_RATIO = 200
MAX_XML_BYTES = 150 * (1 << 20)
MAX_XML_DEPTH = 200
_DAMAGE = (OSError, EOFError, zlib.error, lzma.LZMAError)


def safe_relative(name: str) -> PurePosixPath | None:
    """A path that stays inside its folder, or None. Accepts Windows separators."""
    if not name or "\x00" in name or len(name) > 1024:
        return None
    path = PurePosixPath(name.replace("\\", "/"))
    if path.is_absolute() or not path.parts:
        return None
    if ".." in path.parts or re.fullmatch(r"[A-Za-z]:.*", path.parts[0]):
        return None
    return path


def is_clutter(path: PurePosixPath) -> bool:
    """Files the operating system adds: resource forks, thumbnails, hidden files."""
    return any(part == "__MACOSX" or part.startswith(".") for part in path.parts)


def unpack(archive: Path, folder: Path, max_bytes: int) -> dict[str, Path]:
    """Extract a ZIP into ``folder`` under made-up names. Returns archive path → file.

    Sizes are counted while reading, so a false size in the header does not help an
    attacker, and no name from the archive is ever used as a path on disk.
    """
    files: dict[str, Path] = {}
    total = 0
    try:
        with zipfile.ZipFile(archive) as source:
            entries = [entry for entry in source.infolist() if not entry.is_dir()]
            if len(entries) > MAX_ARCHIVE_FILES:
                raise ProjectImportError(
                    f"{archive.name} holds more than {MAX_ARCHIVE_FILES} files"
                )
            for index, entry in enumerate(entries):
                path = safe_relative(entry.filename)
                if path is None or stat.S_ISLNK(entry.external_attr >> 16):
                    raise ProjectImportError(
                        f"The archive has an unsafe path ({entry.filename[:100]!r})"
                    )
                if is_clutter(path):
                    continue
                if entry.flag_bits & 0x1:
                    raise ProjectImportError("The archive is password protected")
                target = folder / f"{index:05d}{path.suffix.lower()[:12]}"
                is_audio = target.suffix in io.EXTENSIONS
                size = 0
                with source.open(entry) as stream, target.open("xb") as out:
                    while chunk := stream.read(_CHUNK):
                        size += len(chunk)
                        total += len(chunk)
                        if total > max_bytes:
                            raise ProjectImportError(
                                f"The archive holds more than {max_bytes // (1 << 20)} MB"
                            )
                        packed = max(1, entry.compress_size)
                        if not is_audio and size > _CHUNK and size > packed * MAX_RATIO:
                            raise ProjectImportError("The archive expands suspiciously")
                        out.write(chunk)
                files[str(path)] = target
    except (*_DAMAGE, zipfile.BadZipFile, NotImplementedError, RuntimeError) as exc:
        raise ProjectImportError("The archive is damaged or uses an unknown format") from exc
    return files


def read_gzip(path: Path, limit: int = MAX_XML_BYTES) -> Generator[bytes]:
    total = 0
    try:
        with gzip.open(path, "rb") as stream:
            while chunk := stream.read(_CHUNK):
                total += len(chunk)
                if total > limit:
                    raise ProjectImportError(
                        f"The project file is larger than {limit // (1 << 20)} MB"
                    )
                yield chunk
    except _DAMAGE as exc:
        raise ProjectImportError("The project file is damaged") from exc


def read_plain(path: Path, limit: int = MAX_XML_BYTES) -> Generator[bytes]:
    if path.stat().st_size > limit:
        raise ProjectImportError(f"The project file is larger than {limit // (1 << 20)} MB")
    with path.open("rb") as stream:
        while chunk := stream.read(_CHUNK):
            yield chunk


def parse_xml(chunks: Generator[bytes]) -> ET.Element:
    """Parse XML that has no document type: no entities, no external references."""
    builder = ET.TreeBuilder()
    parser: Any = expat.ParserCreate()
    parser.buffer_text = True
    depth = 0

    def start(tag: str, attributes: dict[str, str]) -> None:
        nonlocal depth
        depth += 1
        if depth > MAX_XML_DEPTH:
            raise ProjectImportError("The project file is nested too deeply")
        builder.start(tag, attributes)

    def end(tag: str) -> None:
        nonlocal depth
        depth -= 1
        builder.end(tag)

    def refuse(*_: object) -> None:
        raise ProjectImportError("The project file declares a document type, which is not allowed")

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = builder.data
    parser.StartDoctypeDeclHandler = refuse
    parser.EntityDeclHandler = refuse
    try:
        for chunk in chunks:
            parser.Parse(chunk, False)
        parser.Parse(b"", True)
        return builder.close()
    except (expat.ExpatError, AssertionError) as exc:
        raise ProjectImportError(f"The project file is not valid XML: {exc}") from exc
    finally:
        chunks.close()  # Windows cannot delete a file that is still open.
