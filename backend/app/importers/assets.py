"""Finding the audio files a project refers to among the files the user gave."""

from collections.abc import Iterable, Mapping
from pathlib import PurePosixPath


def _parts(reference: str) -> tuple[str, ...]:
    path = PurePosixPath(reference.replace("\\", "/"))
    return tuple(part.casefold() for part in path.parts if part not in ("/", ".", ".."))


def resolve(
    references: Iterable[str], files: Iterable[str], relinked: Mapping[str, str] | None = None
) -> tuple[dict[str, str], dict[str, list[str]]]:
    """Match references to files. Returns (reference → file, reference → candidates).

    The match is by file name, and the candidate whose folders agree the most wins. When
    several files fit equally well, nothing is guessed: the user chooses.
    """
    relinked = relinked or {}
    by_name: dict[str, list[tuple[tuple[str, ...], str]]] = {}
    available = set(files)
    for file in sorted(available):
        parts = _parts(file)
        if parts:
            by_name.setdefault(parts[-1], []).append((parts, file))
    found: dict[str, str] = {}
    unclear: dict[str, list[str]] = {}
    for reference in dict.fromkeys(references):
        chosen = relinked.get(reference)
        if chosen in available:
            found[reference] = chosen
            continue
        wanted = _parts(reference)
        candidates = by_name.get(wanted[-1], []) if wanted else []
        scores = [(_common_tail(wanted, parts), file) for parts, file in candidates]
        best = max((score for score, _ in scores), default=0)
        top = [file for score, file in scores if score == best]
        if len(top) == 1:
            found[reference] = top[0]
        else:
            unclear[reference] = top
    return found, unclear


def _common_tail(a: tuple[str, ...], b: tuple[str, ...]) -> int:
    count = 0
    for left, right in zip(reversed(a), reversed(b), strict=False):
        if left != right:
            break
        count += 1
    return count
