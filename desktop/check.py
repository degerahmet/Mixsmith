#!/usr/bin/env python3
"""Test a running desktop app through its API, the way the browser uses it.

    python3 desktop/check.py --data <its DATA_DIR> [--vocals]

Start the app first, with DATA_DIR set to an empty folder: this creates a project. Any
Python 3.12+ will do; it uses only the standard library.
"""

import argparse
import io
import json
import math
import struct
import sys
import time
import urllib.error
import urllib.request
import wave
from pathlib import Path
from typing import Any

RATE = 44_100
SECONDS = 4
START_SECONDS = 180
JOB_SECONDS = 900


def tone() -> bytes:
    frames = bytearray()
    for index in range(RATE * SECONDS):
        value = 0.3 * math.sin(2 * math.pi * 220 * index / RATE)
        frames += struct.pack("<hh", int(value * 32767), int(value * 16384))
    file = io.BytesIO()
    with wave.open(file, "wb") as out:
        out.setnchannels(2)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(bytes(frames))
    return file.getvalue()


class App:
    def __init__(self, url: str) -> None:
        self.url = url

    def fetch(
        self, path: str, method: str = "GET", body: bytes | None = None, **headers: str
    ) -> bytes:
        names = {name.replace("_", "-"): value for name, value in headers.items()}
        request = urllib.request.Request(self.url + path, body, names, method=method)
        with urllib.request.urlopen(request, timeout=120) as response:
            content: bytes = response.read()
        return content

    def json(self, path: str, method: str = "GET", data: object = None) -> Any:
        body = None if data is None else json.dumps(data).encode()
        return json.loads(self.fetch(path, method, body, Content_Type="application/json"))

    def wait(self, path: str) -> Any:
        """Until the job at this path has ended."""
        deadline = time.monotonic() + JOB_SECONDS
        while time.monotonic() < deadline:
            job = self.json(path)
            if job["status"] not in ("queued", "running"):
                assert job["status"] == "done", job
                return job
            time.sleep(0.5)
        raise TimeoutError(path)


def find(data: Path) -> App:
    deadline = time.monotonic() + START_SECONDS
    while time.monotonic() < deadline:
        try:
            app = App(f"http://127.0.0.1:{int((data / 'desktop.port').read_text())}")
            assert app.json("/health")["database"] == "ok"
            return app
        except (OSError, ValueError):
            time.sleep(0.5)
    log = data / "logs" / "mixsmith.log"
    print(log.read_text("utf-8") if log.is_file() else "There is no log.", file=sys.stderr)
    raise TimeoutError("The app did not start")


def check(app: App, data: Path, vocals: bool) -> None:
    page = app.fetch("/").decode()
    assert 'id="root"' in page
    script = page.split('type="module"')[1].split('src="')[1].split('"')[0]
    with urllib.request.urlopen(app.url + script) as response:
        assert "javascript" in response.headers["Content-Type"], response.headers
    assert app.fetch("/studio/any/master").decode() == page
    try:
        app.fetch("/", Host="example.com")
        raise AssertionError("Another host name was accepted")
    except urllib.error.HTTPError as error:
        assert error.code == 400, error
    assert Path(app.json("/api/system")["data_dir"]) == data
    print("ok  web app, API, and database")

    project = app.json("/api/projects", "POST", {"name": "Desktop check"})
    base = f"/api/projects/{project['id']}"
    session = f"{base}/sessions/{app.json(f'{base}/sessions')[0]['id']}"
    edge = "mixsmith-check"
    head = f'--{edge}\r\nContent-Disposition: form-data; name="files"; filename="tone.wav"\r\n'
    body = (
        f"{head}Content-Type: audio/wav\r\n\r\n".encode() + tone() + f"\r\n--{edge}--\r\n".encode()
    )
    kind = f"multipart/form-data; boundary={edge}"
    track = json.loads(app.fetch(f"{session}/tracks", "POST", body, Content_Type=kind))
    track = track["tracks"][0]
    # Pedalboard, librosa's resampler, and the mixer all take part.
    effects = [{"type": "compressor"}, {"type": "reverb"}]
    app.json(f"{base}/tracks/{track['id']}", "PATCH", {"effects": effects})
    render = app.json(f"{session}/renders", "POST", {"sample_rate": 48_000})
    render = app.wait(f"{base}/renders/{render['id']}")
    assert app.fetch(f"{base}/renders/{render['id']}/file")[:4] in (b"RIFF", b"fLaC")
    app.json(f"{session}/structure", "POST")
    print("ok  import, effects, render, and song structure")

    support = app.json("/api/audio/separation")
    assert support["available"] == vocals, support
    if vocals:
        job = app.json(f"{base}/tracks/{track['id']}/separations", "POST")
        job = app.wait(f"{base}/separations/{job['id']}")
        assert job["vocals_track_id"] and job["instrumental_track_id"], job
        print("ok  vocal separation")


def main() -> None:
    parser = argparse.ArgumentParser(description="Test a running desktop app.")
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--vocals", action="store_true", help="the package has vocal separation")
    options = parser.parse_args()
    data = options.data.resolve()
    check(find(data), data, options.vocals)


if __name__ == "__main__":
    main()
