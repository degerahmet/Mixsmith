"""The desktop app: one process with the studio, the API, and a small window to quit it.

    python -m app.desktop

The packages for macOS and Windows (desktop/build.py) start this. It serves the built web app
and the API from one address on this machine and opens it in the browser. Projects are kept in
"Mixsmith Projects" in the home folder, the same place as ``scripts/dev.py --full``.

Nothing from the app is imported at the top: the settings are read on import, and ``prepare``
has to set the environment first.
"""

import contextlib
import json
import mimetypes
import os
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
from collections.abc import Callable
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any

if TYPE_CHECKING:
    import uvicorn
    from fastapi import FastAPI

BACKEND = Path(__file__).resolve().parents[1]
# The folder that holds backend/ and, in a package, web/, separator-python/, and models/.
BUNDLE = BACKEND.parent
HOST = "127.0.0.1"
# Browsers keep the theme and layout per address, so the port stays the same if it can.
FIRST_PORT = 8420
PORTS = 20
START_TIMEOUT_SECONDS = 120
# Programs started from the Finder do not get the PATH of the shell.
MAC_PATHS = ("/opt/homebrew/bin", "/usr/local/bin")


# Environment


def web_folder() -> Path:
    packaged = BUNDLE / "web"
    return packaged if packaged.is_dir() else BUNDLE / "frontend" / "dist"


def prepare() -> Path:
    """Set what the settings read, and return the data folder. Variables that are set win."""
    data = Path(os.environ.get("DATA_DIR") or Path.home() / "Mixsmith Projects")
    data = data.expanduser().resolve()
    data.mkdir(parents=True, exist_ok=True)
    os.environ["DATA_DIR"] = str(data)
    os.environ.setdefault("ENVIRONMENT", "production")
    os.environ.setdefault("SECRET_KEY_FILE", str(data / "secret_key"))
    # The web app comes from the same address, so no other origin needs access.
    os.environ.setdefault("CORS_ORIGINS", "")
    # Librosa compiles some functions on first use. The app's own folder is read-only.
    os.environ.setdefault("NUMBA_CACHE_DIR", str(data / "cache" / "numba"))
    if (BUNDLE / "separator-python").is_dir():
        os.environ.setdefault("SEPARATOR_VENV", str(BUNDLE / "separator-python"))
    if (BUNDLE / "models").is_dir():
        os.environ.setdefault("SEPARATION_MODELS_DIR", str(BUNDLE / "models"))
    if sys.platform == "darwin":
        path = os.environ.get("PATH", "")
        missing = [folder for folder in MAC_PATHS if folder not in path.split(os.pathsep)]
        os.environ["PATH"] = os.pathsep.join([path, *missing])
    os.chdir(BACKEND)
    return data


def log_to_file(data: Path) -> Path:
    """An app without a terminal has no output, so messages of this run go to a file."""
    folder = data / "logs"
    folder.mkdir(exist_ok=True)
    file = folder / "mixsmith.log"
    stream = file.open("w", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = stream
    return file


def hide_consoles() -> None:
    """On Windows, a program without a console flashes one for every tool that it starts."""
    if sys.platform == "win32":
        original = subprocess.Popen.__init__

        def quiet(self: Any, *args: Any, **options: Any) -> None:
            options["creationflags"] = options.get("creationflags", 0) | subprocess.CREATE_NO_WINDOW
            original(self, *args, **options)

        subprocess.Popen.__init__ = quiet  # type: ignore[method-assign]
        # Codex starts the MCP server with this, which needs the variant with input and output.
        console = Path(sys.executable).with_name("python.exe")
        if console.is_file():
            sys.executable = str(console)


# One instance per data folder


def lock(data: Path) -> IO[str] | None:
    """Hold the data folder until this process ends, or return None if another one does."""
    file = (data / "desktop.lock").open("a+")
    try:
        if sys.platform == "win32":
            import msvcrt

            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        file.close()
        return None
    return file


def answers(url: str) -> bool:
    try:
        with urllib.request.urlopen(f"{url}/health", timeout=2) as response:
            return bool(json.load(response)["app"] == "Mixsmith")
    except (OSError, ValueError, KeyError, TypeError):
        return False


def open_running(data: Path) -> bool:
    """Show the instance that holds the data folder. It may still be starting."""
    deadline = time.monotonic() + START_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        with contextlib.suppress(OSError, ValueError):
            url = f"http://{HOST}:{int((data / 'desktop.port').read_text())}"
            if answers(url):
                webbrowser.open(url)
                return True
        time.sleep(0.5)
    return False


# Server


def reserve_port() -> socket.socket:
    for port in [*range(FIRST_PORT, FIRST_PORT + PORTS), 0]:
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if sys.platform == "win32":
            # Without this, Windows lets two programs listen on the same port.
            server.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            server.bind((HOST, port))
            return server
        except OSError:
            server.close()
    raise OSError("No free port on this computer")


def migrate() -> None:
    from alembic import command
    from alembic.config import Config

    command.upgrade(Config(str(BACKEND / "alembic.ini")), "head")


def add_web_app(app: "FastAPI", folder: Path) -> None:
    """Serve the built web app next to the API. Unknown paths load it, for its own routes."""
    from fastapi import HTTPException
    from fastapi.responses import FileResponse
    from starlette.middleware.trustedhost import TrustedHostMiddleware

    folder = folder.resolve()
    index = folder / "index.html"
    # Windows reads these from the registry, where other programs change them.
    for kind, ending in (
        ("text/javascript", ".js"),
        ("text/css", ".css"),
        ("image/svg+xml", ".svg"),
        ("font/woff2", ".woff2"),
    ):
        mimetypes.add_type(kind, ending)

    def page(path: str) -> FileResponse:
        if path == "api" or path.startswith("api/"):
            raise HTTPException(404, "Not Found")
        file = (folder / path).resolve()
        if file != folder and file.is_relative_to(folder) and file.is_file():
            hashed = path.startswith("assets/")
            cache = "public, max-age=31536000, immutable" if hashed else "no-cache"
            return FileResponse(file, headers={"Cache-Control": cache})
        if path.startswith("assets/"):
            raise HTTPException(404, "Not Found")
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    app.add_api_route("/{path:path}", page, methods=["GET"], include_in_schema=False)
    # Refuse requests that a web page sends here through a name of its own (DNS rebinding).
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=[HOST, "localhost"])


class Studio:
    """The server, on a thread of its own because the window needs the main thread."""

    def __init__(self, data: Path) -> None:
        self.data = data
        self.url: str | None = None
        self.error: str | None = None
        self._server: uvicorn.Server | None = None
        self._stopping = False
        self._thread = threading.Thread(target=self._run, name="studio", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stopping = True
        if self._server is not None:
            self._server.should_exit = True
        self._thread.join(15)

    @property
    def running(self) -> bool:
        return self._thread.is_alive()

    def _run(self) -> None:
        try:
            self._serve()
            if not self._stopping:
                self.error = "The studio stopped unexpectedly."
        except BaseException as error:  # SystemExit too: uvicorn ends that way.
            # Not through logging: Alembic's configuration turns existing loggers off.
            traceback.print_exc()
            self.error = str(error) or type(error).__name__

    def _serve(self) -> None:
        import uvicorn

        index = web_folder() / "index.html"
        if not index.is_file():
            raise FileNotFoundError(f"The web app is missing: {index}")
        migrate()
        from app.main import app

        add_web_app(app, web_folder())
        listener = reserve_port()
        port = listener.getsockname()[1]
        (self.data / "desktop.port").write_text(str(port))
        # Open assistant streams would otherwise keep the server from stopping.
        config = uvicorn.Config(
            app, log_level="warning", access_log=False, timeout_graceful_shutdown=3
        )
        self._server = uvicorn.Server(config)
        self._server.should_exit = self._stopping
        threading.Thread(target=self._announce, args=(port,), daemon=True).start()
        self._server.run(sockets=[listener])

    def _announce(self, port: int) -> None:
        url = f"http://{HOST}:{port}"
        while self.running and not self._stopping:
            if answers(url):
                self.url = url
                return
            time.sleep(0.2)


# Window


def show_window(studio: Studio, log: Path, open_page: Callable[[str], object]) -> None:
    import tkinter as tk
    from tkinter import font, ttk

    if sys.platform == "win32":
        import ctypes

        # Its own taskbar button, and a crisp window on scaled screens.
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Mixsmith.Desktop")
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
        # The installer looks for this name and asks to close Mixsmith first (AppMutex).
        ctypes.windll.kernel32.CreateMutexW(None, False, "MixsmithDesktop")

    root = tk.Tk(className="Mixsmith")
    root.title("Mixsmith")
    root.resizable(False, False)
    if sys.platform == "win32" and (BUNDLE / "icon.ico").is_file():
        root.iconbitmap(default=str(BUNDLE / "icon.ico"))
    frame = ttk.Frame(root, padding=24)
    frame.grid()
    status = tk.StringVar(value="Starting Mixsmith…")
    detail = tk.StringVar(value="The first start can take a minute.")
    title = font.nametofont("TkDefaultFont").copy()
    title.configure(size=15, weight="bold")
    ttk.Label(frame, textvariable=status, font=title).grid(columnspan=2, sticky="w")
    ttk.Label(frame, textvariable=detail, wraplength=360, justify="left").grid(
        columnspan=2, sticky="w", pady=(8, 20)
    )

    def show() -> None:
        if studio.url:
            open_page(studio.url)

    def leave() -> None:
        status.set("Stopping…")
        root.update_idletasks()
        root.destroy()

    button = ttk.Button(frame, text="Open Mixsmith", command=show, state="disabled")
    button.grid(row=2, column=0, sticky="w")
    ttk.Button(frame, text="Quit", command=leave).grid(row=2, column=1, sticky="e")
    root.protocol("WM_DELETE_WINDOW", leave)
    if sys.platform == "darwin":
        root.createcommand("::tk::mac::ReopenApplication", show)
        root.createcommand("::tk::mac::Quit", leave)

    def poll(opened: bool = False) -> None:
        if studio.error:
            status.set("Mixsmith could not run")
            detail.set(f"{studio.error}\n\nDetails: {log}")
            button.configure(state="disabled")
            return
        if studio.url and not opened:
            opened = True
            status.set("Mixsmith is running")
            detail.set(
                f"It is open in your browser at {studio.url}\n\n"
                "Keep this window open while you work. Closing it stops Mixsmith; "
                "your work is saved."
            )
            button.configure(state="normal")
            show()
        root.after(250, poll, opened)

    poll()
    root.mainloop()


def main() -> None:
    data = prepare()
    held = lock(data)
    if held is None:
        sys.exit(0 if open_running(data) else 1)
    log = log_to_file(data)
    hide_consoles()
    (data / "desktop.port").unlink(missing_ok=True)
    studio = Studio(data)
    studio.start()
    show_window(studio, log, webbrowser.open)
    studio.stop()
    # A render on a worker thread would keep the process alive without its window.
    sys.stdout.flush()
    os._exit(0)


if __name__ == "__main__":
    main()
