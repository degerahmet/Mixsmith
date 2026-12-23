#!/usr/bin/env python3
"""Set up and start Mixsmith without Docker.

    python3 scripts/dev.py --full     everything, with vocal separation, and open the browser
    python3 scripts/dev.py            install what is missing, then start the studio
    python3 scripts/dev.py --demo     also create a demo project with a generated song
    python3 scripts/dev.py --setup    install only
    python3 scripts/dev.py --check    start with an empty data folder, test it, and stop

Both dependency lists come from lock files, so everyone gets the same versions. Running it
again only installs when a lock file changed. Needs Python 3.12+ and Node 22.22+; this file
uses only the standard library.
"""

import argparse
import hashlib
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
VENV = BACKEND / ".venv"
VENV_PYTHON = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
LOCK = BACKEND / "requirements-dev.lock"
STAMP = ".mixsmith-lock"
MIN_PYTHON = (3, 12)
MIN_NODE = (22, 22)
START_TIMEOUT_SECONDS = 90


def fail(message: str) -> None:
    sys.exit(f"\nerror: {message}")


def say(message: str) -> None:
    print(message, flush=True)


def run(command: list[str], cwd: Path, env: "dict[str, str] | None" = None) -> None:
    try:
        subprocess.run(command, cwd=cwd, env=env, check=True)
    except subprocess.CalledProcessError as error:
        fail(f"{' '.join(command[:4])} ... failed with exit code {error.returncode}")


# Requirements


def find_python() -> str:
    """This Python if it is new enough, else a newer one on PATH."""
    if sys.version_info >= MIN_PYTHON:
        return sys.executable
    for minor in range(20, MIN_PYTHON[1] - 1, -1):
        if found := shutil.which(f"python3.{minor}"):
            return found
    fail("Python 3.12 or newer is required: https://www.python.org/downloads/")
    raise AssertionError


def find_node() -> str:
    node = shutil.which("node")
    if node is None or shutil.which("npm") is None:
        fail("Node 22.22 or newer with npm is required: https://nodejs.org/")
    version = subprocess.run([node, "--version"], capture_output=True, text=True).stdout.strip()
    if tuple(int(part) for part in version.lstrip("v").split(".")[:2]) < MIN_NODE:
        fail(f"Node 22.22 or newer is required, and this is {version}: https://nodejs.org/")
    return node


def report_optional_tools() -> None:
    """Say what the optional tools add. Mixsmith works without all of them."""
    say("\nOptional tools (Mixsmith works without them):")
    ffmpeg = shutil.which("ffmpeg")
    say(f"  FFmpeg     {'found' if ffmpeg else 'not found: only needed for unusual audio files'}")
    url = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
    try:
        with urllib.request.urlopen(f"{url}/api/version", timeout=1):
            ollama = "running: the local assistant can be used"
    except (OSError, ValueError):
        ollama = "not running" if shutil.which("ollama") else "not found"
        ollama += ": the local assistant stays off (docs/local-models.md)"
    say(f"  Ollama     {ollama}")
    codex = shutil.which("codex")
    codex_text = "found: cloud, stays off until you allow it in Settings"
    say(f"  Codex CLI  {codex_text if codex else 'not found: the cloud assistant stays off'}\n")


# Setup


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def installed(stamp: Path, lock: Path) -> bool:
    return stamp.is_file() and stamp.read_text().strip() == digest(lock)


def setup() -> None:
    python = find_python()
    find_node()

    stamp = VENV / STAMP
    if not VENV_PYTHON.exists():
        say("Creating backend/.venv")
        result = subprocess.run([python, "-m", "venv", str(VENV)])
        if result.returncode != 0:
            shutil.rmtree(VENV, ignore_errors=True)
            fail(
                "Could not create a virtual environment. On Debian or Ubuntu: "
                "apt install python3-venv"
            )
    if not installed(stamp, LOCK):
        say("Installing the backend from backend/requirements-dev.lock")
        has_pip = subprocess.run([str(VENV_PYTHON), "-m", "pip", "--version"], capture_output=True)
        if has_pip.returncode != 0:  # an environment made by uv
            run([str(VENV_PYTHON), "-m", "ensurepip"], BACKEND)
        pip = [str(VENV_PYTHON), "-m", "pip", "install", "--quiet", "--disable-pip-version-check"]
        run([*pip, "--require-hashes", "-r", str(LOCK)], BACKEND)
        run([*pip, "--no-deps", "-e", "."], BACKEND)
        stamp.write_text(digest(LOCK))

    lock = FRONTEND / "package-lock.json"
    stamp = FRONTEND / "node_modules" / STAMP
    if not installed(stamp, lock):
        say("Installing the frontend from frontend/package-lock.json")
        npm = shutil.which("npm")
        assert npm is not None
        run([npm, "ci", "--no-audit", "--no-fund"], FRONTEND)
        stamp.write_text(digest(lock))


def keep_data_outside() -> None:
    """Put projects in ~/Mixsmith Projects, so a new download of Mixsmith finds them again.

    Only for a first installation: an existing .env or existing projects stay as they are.
    """
    settings = ROOT / ".env"
    if settings.exists() or (BACKEND / "data" / "mixsmith.db").exists():
        return
    folder = (Path.home() / "Mixsmith Projects").as_posix()
    quoted = folder.replace("\\", "\\\\").replace("'", "\\'")  # As python-dotenv reads it.
    settings.write_text(
        "# Projects, settings, and the vocal model. See .env.example for more.\n"
        f"DATA_DIR='{quoted}'\n",
        encoding="utf-8",
    )
    say(f"Your projects will be kept in {folder}")


def setup_vocals() -> None:
    """The studio is useful without vocal separation, so a problem here does not stop it."""
    script = ROOT / "scripts" / "setup_vocals.py"
    if subprocess.run([sys.executable, str(script), "--yes"], cwd=ROOT).returncode != 0:
        say(
            "\nVocal separation was not installed; the reason is above. Everything else works.\n"
            "Run the same command again to retry."
        )


# Running


def port_is_free(port: int) -> bool:
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", port)) != 0


def fetch(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=5) as response:
        body: bytes = response.read()
    return body


def wait_for(url: str, process: "subprocess.Popen[bytes]", name: str) -> None:
    deadline = time.monotonic() + START_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if process.poll() is not None:
            fail(f"The {name} stopped during startup. Its messages are above.")
        try:
            fetch(url)
            return
        except (urllib.error.URLError, OSError):
            time.sleep(0.3)
    fail(f"The {name} did not answer at {url} within {START_TIMEOUT_SECONDS} seconds.")


def start(command: list[str], cwd: Path, env: dict[str, str]) -> "subprocess.Popen[bytes]":
    # Its own process group, so stopping it also stops the reload worker.
    return subprocess.Popen(command, cwd=cwd, env=env, start_new_session=os.name != "nt")


def stop(process: "subprocess.Popen[bytes]") -> None:
    if process.poll() is not None:
        return
    if os.name == "nt":
        process.terminate()
    else:
        os.killpg(process.pid, signal.SIGTERM)
    try:
        process.wait(10)
    except subprocess.TimeoutExpired:
        process.kill()


def serve(options: argparse.Namespace, env: dict[str, str]) -> None:
    for port in (options.api_port, options.web_port):
        if not port_is_free(port):
            fail(
                f"Port {port} is in use. Mixsmith may already be running: open "
                f"http://localhost:{options.web_port}. Otherwise stop the other program, or pass "
                "--api-port and --web-port."
            )
    python = str(VENV_PYTHON)
    run([python, "-m", "alembic", "upgrade", "head"], BACKEND, env)
    if options.demo:
        run([python, "-c", "from app.seed import seed_project; seed_project()"], BACKEND, env)

    api = f"http://127.0.0.1:{options.api_port}"
    web = f"http://localhost:{options.web_port}"
    processes = []
    try:
        backend = start(
            [
                python,
                "-m",
                "uvicorn",
                "app.main:app",
                "--port",
                str(options.api_port),
                "--reload",
                "--reload-dir",
                "app",
            ],
            BACKEND,
            env,
        )
        processes.append(backend)
        frontend = start(
            [
                find_node(),
                "node_modules/vite/bin/vite.js",
                "--port",
                str(options.web_port),
                "--strictPort",
            ],
            FRONTEND,
            {**env, "API_PROXY_TARGET": api},
        )
        processes.append(frontend)
        wait_for(f"{api}/health", backend, "backend")
        wait_for(web, frontend, "frontend")
        if options.check:
            page = fetch(web).decode()
            projects = json.loads(fetch(f"{web}/api/projects"))
            if 'id="root"' not in page or "items" not in projects:
                fail("The studio answered, but not with what was expected.")
            say(
                f"\nCheck passed: the studio, the API, and the database work "
                f"({len(projects['items'])} projects)."
            )
            return
        say(f"\nMixsmith is running at {web} (API docs: {api}/docs). Press Ctrl+C to stop.\n")
        if options.full:
            webbrowser.open(web)
        while all(process.poll() is None for process in processes):
            time.sleep(0.5)
        fail("One of the servers stopped. Its messages are above.")
    except KeyboardInterrupt:
        say("\nStopping")
    finally:
        for process in processes:
            stop(process)


def main() -> None:
    parser = argparse.ArgumentParser(description="Set up and start Mixsmith without Docker.")
    parser.add_argument(
        "--full",
        action="store_true",
        help="also install vocal separation, keep projects in ~/Mixsmith Projects, open the browser",
    )
    parser.add_argument("--demo", action="store_true", help="create the demo project")
    parser.add_argument("--setup", action="store_true", help="install only, start nothing")
    parser.add_argument(
        "--check", action="store_true", help="start with an empty data folder, test it, and stop"
    )
    parser.add_argument("--api-port", type=int, default=8000)
    parser.add_argument("--web-port", type=int, default=5173)
    options = parser.parse_args()

    if options.full:
        keep_data_outside()
    setup()
    if options.full:
        setup_vocals()
    report_optional_tools()
    if options.setup:
        say("Setup is done. Start the studio with: python3 scripts/dev.py")
        return
    # A stop request ends both servers, like Ctrl+C.
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    if hasattr(signal, "SIGHUP"):  # The terminal window was closed.
        signal.signal(signal.SIGHUP, signal.default_int_handler)
    if options.check:
        with tempfile.TemporaryDirectory(prefix="mixsmith-check-") as folder:
            env = {**os.environ, "DATA_DIR": folder}
            env.pop("DATABASE_URL", None)
            serve(options, env)
    else:
        serve(options, dict(os.environ))


if __name__ == "__main__":
    main()
