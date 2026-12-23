#!/usr/bin/env python3
"""Install the optional vocal separation. Asks before it downloads anything.

    python3 scripts/setup_vocals.py          show what is needed, ask, then install
    python3 scripts/setup_vocals.py --yes    install without asking

It makes a Python environment of its own (backend/.venv-separator), because the separation
library and the backend need different versions of the same package, and puts the model in
DATA_DIR/models/separation. Every file is checked against a hash. To uninstall, delete those
two folders. Run scripts/dev.py once first; this file uses only the standard library.
"""

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

from dev import BACKEND, STAMP, VENV_PYTHON, digest, fail, installed, run, say

SEPARATOR = BACKEND / "separator"
LOCK = SEPARATOR / "requirements.lock"
MODEL = json.loads((SEPARATOR / "model.json").read_text())
# Rough size of the environment on disk. On Linux, PyTorch brings its CUDA libraries.
ENVIRONMENT_MB = 7000 if sys.platform.startswith("linux") else 1500
CHUNK = 1 << 20


def find_python() -> str:
    """A Python that every package in the lock file has a build for: 3.12 to 3.14."""
    for name in (sys.executable, "python3.13", "python3.12", "python3.14"):
        path = shutil.which(name)
        if path is None:
            continue
        code = "import sys; print('.'.join(map(str, sys.version_info[:3])))"
        done = subprocess.run([path, "-c", code], capture_output=True, text=True)
        version = tuple(int(part) for part in done.stdout.strip().split(".") if part)
        # audio-separator does not support 3.14.1.
        if (3, 12) <= version[:2] <= (3, 14) and version != (3, 14, 1):
            return path
    fail("Vocal separation needs Python 3.12, 3.13, or 3.14: https://www.python.org/downloads/")
    raise AssertionError


def backend_paths() -> "tuple[Path, Path]":
    """The environment and model folders the backend looks in, with its .env applied."""
    if not VENV_PYTHON.exists():
        fail("Set up Mixsmith first: python3 scripts/dev.py --setup")
    code = (
        "from app.core.config import settings as s; "
        "print(s.separator_venv); print(s.separation_models_dir)"
    )
    done = subprocess.run(
        [str(VENV_PYTHON), "-c", code], cwd=BACKEND, capture_output=True, text=True
    )
    if done.returncode != 0:
        fail(f"Could not read the settings of the backend:\n{done.stderr}")
    venv, models = done.stdout.strip().splitlines()[-2:]
    return Path(venv), Path(models)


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


def download(file: "dict[str, object]", folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / str(file["name"])
    partial = target.with_name(target.name + ".partial")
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


def install_environment(venv: Path) -> None:
    python = venv / VENV_PYTHON.relative_to(VENV_PYTHON.parents[1])
    if not python.exists():
        say(f"Creating {venv}")
        run([find_python(), "-m", "venv", str(venv)], BACKEND)
    say("Installing the separation library (this can take a few minutes)")
    # --no-deps: the lock file is complete, and leaves out what this model does not use.
    pip = [str(python), "-m", "pip", "install", "--disable-pip-version-check", "--no-deps"]
    run([*pip, "--quiet", "--require-hashes", "-r", str(LOCK)], BACKEND)
    (venv / STAMP).write_text(digest(LOCK))


def main() -> None:
    parser = argparse.ArgumentParser(description="Install the optional vocal separation.")
    parser.add_argument("--yes", action="store_true", help="do not ask before downloading")
    options = parser.parse_args()

    venv, models = backend_paths()
    needs_environment = not installed(venv / STAMP, LOCK)
    files = missing_files(models)
    if not needs_environment and not files:
        say("Vocal separation is already installed.")
        return

    model_mb = sum(int(str(file["size"])) for file in files) // CHUNK + bool(files)
    needed = model_mb + (ENVIRONMENT_MB if needs_environment else 0)
    say("Vocal separation runs on this computer. Installing it needs about:")
    if needs_environment:
        say(f"  {ENVIRONMENT_MB} MB  python-audio-separator (MIT) and PyTorch, in {venv}")
    if files:
        say(f"  {model_mb} MB  {MODEL['name']} ({MODEL['license']}), in {models}")
    # Both folders are usually on the same disk, so ask for the sum on each.
    free = min(free_mb(venv), free_mb(models))
    if free < needed:
        fail(f"This needs about {needed} MB, and only {free} MB is free. Nothing was installed.")
    if not options.yes:
        try:
            answer = input("Download and install? [y/N] ")
        except EOFError:
            answer = ""
        if answer.strip().lower() not in ("y", "yes"):
            say("Nothing was installed.")
            return
    if needs_environment:
        install_environment(venv)
    for file in files:
        download(file, models)
    say('Done. Select a track in the studio and choose "Separate vocals".')


if __name__ == "__main__":
    main()
