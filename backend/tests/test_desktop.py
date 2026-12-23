"""The desktop app: its web pages, its lock, and its environment. The packages themselves are
tested by desktop/check.py."""

import socket
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import desktop
from app.core.config import Settings


@pytest.fixture
def web(tmp_path: Path) -> TestClient:
    folder = tmp_path / "web"
    (folder / "assets").mkdir(parents=True)
    (folder / "index.html").write_text("<div id=root>")
    (folder / "assets" / "app-1.js").write_text("1")
    (tmp_path / "secret").write_text("private")
    app = FastAPI()
    app.add_api_route("/api/projects", lambda: ["one"])
    desktop.add_web_app(app, folder)
    return TestClient(app, base_url="http://127.0.0.1:8420")


def test_the_web_app_is_served_next_to_the_api(web: TestClient) -> None:
    assert web.get("/api/projects").json() == ["one"]
    script = web.get("/assets/app-1.js")
    assert script.headers["content-type"].startswith("text/javascript")
    assert "immutable" in script.headers["cache-control"]
    for path in ("/", "/projects", "/studio/some-id/master"):
        page = web.get(path)
        assert page.text == "<div id=root>"
        assert page.headers["cache-control"] == "no-cache"


@pytest.mark.parametrize("path", ["/api/nothing", "/api", "/assets/old.js"])
def test_missing_files_and_endpoints_are_not_the_web_app(web: TestClient, path: str) -> None:
    assert web.get(path).status_code == 404


def test_files_outside_the_web_folder_are_not_served(web: TestClient) -> None:
    assert "private" not in web.get("/%2e%2e/secret").text
    assert "private" not in web.get("/..%2fsecret").text


def test_other_host_names_are_refused(web: TestClient) -> None:
    assert web.get("/api/projects", headers={"host": "example.com"}).status_code == 400
    assert web.get("/api/projects", headers={"host": "localhost:8420"}).status_code == 200


def test_only_one_instance_holds_a_data_folder(tmp_path: Path) -> None:
    first = desktop.lock(tmp_path)
    assert first is not None
    assert desktop.lock(tmp_path) is None
    first.close()
    again = desktop.lock(tmp_path)
    assert again is not None
    again.close()


def test_a_taken_port_is_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    with socket.socket() as other:
        other.bind((desktop.HOST, 0))
        other.listen()
        taken = other.getsockname()[1]
        monkeypatch.setattr(desktop, "FIRST_PORT", taken)
        monkeypatch.setattr(desktop, "PORTS", 1)
        with desktop.reserve_port() as mine:
            assert mine.getsockname()[1] != taken


def test_a_package_brings_vocal_separation_and_a_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("separator-python", "models", "backend"):
        (tmp_path / name).mkdir()
    # Registers every variable, so that what prepare() sets is undone after the test.
    for name in (
        "ENVIRONMENT",
        "SECRET_KEY",
        "SECRET_KEY_FILE",
        "CORS_ORIGINS",
        "NUMBA_CACHE_DIR",
        "SEPARATOR_VENV",
        "SEPARATION_MODELS_DIR",
        "DATABASE_URL",
        "PATH",
    ):
        monkeypatch.setenv(name, "")
        if name != "PATH":
            monkeypatch.delenv(name)
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "Projects"))
    monkeypatch.setattr(desktop, "BUNDLE", tmp_path)
    monkeypatch.setattr(desktop, "BACKEND", tmp_path / "backend")
    monkeypatch.chdir(tmp_path)

    assert desktop.prepare() == tmp_path / "Projects"
    settings = Settings()
    assert settings.data_dir == tmp_path / "Projects"
    assert settings.separator_venv == tmp_path / "separator-python"
    assert settings.separation_models_dir == tmp_path / "models"
    assert settings.environment == "production"
    assert len(settings.secret_key) >= 32
    assert settings.cors_origins == []
