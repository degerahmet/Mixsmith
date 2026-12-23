#!/usr/bin/env python3
"""Install the optional vocal separation. Asks before it downloads anything.

    python3 scripts/setup_vocals.py          show what is needed, ask, then install
    python3 scripts/setup_vocals.py --yes    install without asking

It makes a Python environment of its own (backend/.venv-separator), because the separation
library and the backend need different versions of the same package, and puts the model in
DATA_DIR/models/separation. Every file is checked against a hash. To uninstall, delete those
two folders. Run scripts/dev.py once first; this file uses only the standard library.
For Docker, see docs/vocal-separation.md.
"""

import argparse
import os
import shutil
import ssl
import subprocess
import sys
from pathlib import Path

from dev import BACKEND, STAMP, VENV_PYTHON, digest, fail, installed, run, say

SEPARATOR = BACKEND / "separator"
sys.path.insert(0, str(SEPARATOR))
from download_model import MODEL, download, free_mb, missing_files, size_mb  # noqa: E402

LOCK = SEPARATOR / "requirements.lock"
# Rough size of the environment on disk. On Linux, PyTorch brings its CUDA libraries.
ENVIRONMENT_MB = 7000 if sys.platform.startswith("linux") else 1500


def find_python() -> str:
    """Python 3.12 or 3.13. The packages also install on 3.14, but the model cannot be loaded
    there: the beartype version that audio-separator needs does not know its type hints."""
    for name in (sys.executable, "python3.13", "python3.12"):
        path = shutil.which(name)
        if path is None:
            continue
        code = "import sys; print('.'.join(map(str, sys.version_info[:2])))"
        done = subprocess.run([path, "-c", code], capture_output=True, text=True)
        version = tuple(int(part) for part in done.stdout.strip().split(".") if part)
        if version in ((3, 12), (3, 13)):
            return path
    fail("Vocal separation needs Python 3.12 or 3.13: https://www.python.org/downloads/")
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


def find_certificates() -> None:
    """Python from python.org finds no root certificates on a Mac until a file of its own is
    run. The backend's environment has a set, so use that one."""
    paths = ssl.get_default_verify_paths()
    if paths.cafile is None and paths.capath is None:
        code = "import certifi; print(certifi.where())"
        done = subprocess.run([str(VENV_PYTHON), "-c", code], capture_output=True, text=True)
        if done.returncode == 0:
            os.environ["SSL_CERT_FILE"] = done.stdout.strip()


def works(venv: Path) -> bool:
    """False for an environment that was made with a Python the model does not load on."""
    config = venv / "pyvenv.cfg"
    lines = config.read_text().splitlines() if config.is_file() else []
    versions = [line.partition("=")[2].strip() for line in lines if line.startswith("version")]
    return any(version.startswith(("3.12.", "3.13.")) for version in versions)


def install_environment(venv: Path) -> None:
    python = venv / VENV_PYTHON.relative_to(VENV_PYTHON.parents[1])
    if not python.exists() or not works(venv):
        say(f"Creating {venv}")
        run([find_python(), "-m", "venv", "--clear", str(venv)], BACKEND)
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
    needs_environment = not (installed(venv / STAMP, LOCK) and works(venv))
    files = missing_files(models)
    if not needs_environment and not files:
        say("Vocal separation is already installed.")
        return

    model_mb = size_mb(files)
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
    find_certificates()
    for file in files:
        download(file, models)
    say('Done. Select a track in the studio and choose "Separate vocals".')


if __name__ == "__main__":
    main()
