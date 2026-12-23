"""Fetch the model of vocal separation, and check it against its hash.

    python -m separator.download_model    inside the Docker backend, in /app

Without Docker, scripts/setup_vocals.py does this and installs the environment too. The
functions here use only the standard library, because that script imports them.
"""

import hashlib
import json
import shutil
import sys
import time
import urllib.request
from pathlib import Path

MODEL = json.loads((Path(__file__).resolve().parent / "model.json").read_text("utf-8"))
CHUNK = 1 << 20
# A part file that has not grown for this long is left over from a crash.
STALLED_SECONDS = 120


def fail(message: str) -> None:
    sys.exit(f"\nerror: {message}")


def free_mb(folder: Path) -> int:
    while not folder.exists():
        folder = folder.parent
    return shutil.disk_usage(folder).free // CHUNK


def file_hash(path: Path) -> str:
    result = hashlib.sha256()
    with path.open("rb") as file:
        while chunk := file.read(CHUNK):
            result.update(chunk)
    return result.hexdigest()


def missing_files(models: Path) -> "list[dict[str, object]]":
    return [
        file
        for file in MODEL["files"]
        if not (models / file["name"]).is_file()
        or file_hash(models / file["name"]) != file["sha256"]
    ]


def size_mb(files: "list[dict[str, object]]") -> int:
    return sum(int(str(file["size"])) for file in files) // CHUNK + bool(files)


def download(file: "dict[str, object]", folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / str(file["name"])
    partial = target.with_name(target.name + ".partial")
    if partial.is_file() and time.time() - partial.stat().st_mtime < STALLED_SECONDS:
        fail(f"{target.name} is already being downloaded. Wait for it to finish.")
    size = int(str(file["size"]))
    try:
        with urllib.request.urlopen(str(file["url"]), timeout=60) as response:
            done, shown = 0, -1
            with partial.open("wb") as out:
                while chunk := response.read(CHUNK):
                    out.write(chunk)
                    done += len(chunk)
                    percent = done * 100 // size
                    if percent != shown:
                        print(f"\r  {target.name}: {percent}%", end="", flush=True)
                        shown = percent
        print()
        if file_hash(partial) != file["sha256"]:
            fail(f"{target.name} is not the expected file, so it was deleted. Try again later.")
        partial.replace(target)
    except OSError as error:
        fail(f"Could not download {target.name}: {error}")
    finally:
        partial.unlink(missing_ok=True)


def main() -> None:
    from app.core.config import settings

    models = settings.separation_models_dir
    files = missing_files(models)
    if not files:
        print("The model is already here.")
        return
    needed, free = size_mb(files), free_mb(models)
    if free < needed:
        fail(f"The model needs {needed} MB, and only {free} MB is free.")
    print(f"Downloading {MODEL['name']} ({MODEL['license']}), {needed} MB, to {models}")
    for file in files:
        download(file, models)
    print('Done. Select a track in the studio and choose "Separate vocals".')


if __name__ == "__main__":
    main()
