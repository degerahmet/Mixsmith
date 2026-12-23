import json
import shutil
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import create_db_engine
from app.models import AudioSession, Project

FOLDERS = {"originals", "references", "previews", "exports", "session"}


def create_project(client: TestClient, **fields: Any) -> dict[str, Any]:
    payload = {"name": "Midnight Drive", **fields}
    response = client.post("/api/projects", json=payload)
    assert response.status_code == 201, response.text
    project: dict[str, Any] = response.json()
    return project


def read_metadata(project: dict[str, Any]) -> dict[str, Any]:
    path = Path(project["workspace_path"]) / "session" / "project.json"
    data: dict[str, Any] = json.loads(path.read_text())
    return data


# Create


def test_create_project_returns_details_with_defaults(client: TestClient) -> None:
    project = create_project(client, name="  Midnight Drive  ", description="Synthwave single")
    assert project["name"] == "Midnight Drive"
    assert project["description"] == "Synthwave single"
    assert project["settings"] == {
        "sample_rate": 48000,
        "bit_depth": 24,
        "target_lufs": -14.0,
        "true_peak_ceiling_db": -1.0,
        "export_format": "wav",
        "ai_provider": "none",
        "ollama_model": None,
        "genre": None,
    }
    assert project["session_count"] == 1
    assert [s["name"] for s in project["sessions"]] == ["Main mix"]
    assert project["sessions"][0]["sample_rate"] == 48000
    # Times carry an offset so browsers do not read them as local time.
    assert project["created_at"].endswith(("Z", "+00:00"))


def test_create_project_creates_workspace_folders(client: TestClient) -> None:
    project = create_project(client)
    base = Path(project["workspace_path"])
    assert base.parent == settings.projects_dir
    assert base.name == project["id"]
    assert {p.name for p in base.iterdir()} == FOLDERS
    assert {f["name"] for f in project["folders"]} == FOLDERS
    for folder in project["folders"]:
        assert Path(folder["path"]).is_dir()


def test_create_project_writes_session_metadata(client: TestClient) -> None:
    project = create_project(client, settings={"sample_rate": 96000})
    metadata = read_metadata(project)
    assert metadata["format"] == "mixsmith.project"
    assert metadata["id"] == project["id"]
    assert metadata["name"] == "Midnight Drive"
    assert metadata["settings"]["sample_rate"] == 96000
    assert [s["name"] for s in metadata["sessions"]] == ["Main mix"]


def test_create_project_with_custom_settings(client: TestClient) -> None:
    project = create_project(
        client, settings={"sample_rate": 44100, "bit_depth": 16, "ai_provider": "ollama"}
    )
    assert project["settings"]["sample_rate"] == 44100
    assert project["settings"]["ai_provider"] == "ollama"
    # The default session follows the project's format.
    assert project["sessions"][0]["sample_rate"] == 44100
    assert project["sessions"][0]["bit_depth"] == 16


def test_create_project_validates_input(client: TestClient) -> None:
    response = client.post("/api/projects", json={"name": "   "})
    assert response.status_code == 422
    assert response.json()["errors"][0]["field"] == "name"

    response = client.post("/api/projects", json={"name": "x", "settings": {"sample_rate": 12345}})
    assert response.status_code == 422
    assert response.json()["errors"][0]["field"].startswith("settings.sample_rate")

    response = client.post("/api/projects", json={"name": "x", "settings": {"unknown": 1}})
    assert response.status_code == 422


def test_projects_need_no_login(client: TestClient) -> None:
    assert client.get("/api/projects").status_code == 200


# Read and list


def test_list_projects_most_recent_first(client: TestClient) -> None:
    first = create_project(client, name="First")
    create_project(client, name="Second")
    body = client.get("/api/projects").json()
    assert body["total"] == 2
    assert [p["name"] for p in body["items"]] == ["Second", "First"]

    # Renaming counts as a change and moves the project to the top.
    client.patch(f"/api/projects/{first['id']}", json={"name": "First (v2)"})
    body = client.get("/api/projects").json()
    assert [p["name"] for p in body["items"]] == ["First (v2)", "Second"]


def test_list_projects_paginates(client: TestClient) -> None:
    for number in range(3):
        create_project(client, name=f"Song {number}")
    body = client.get("/api/projects?limit=2&offset=2").json()
    assert body["total"] == 3
    assert len(body["items"]) == 1
    assert client.get("/api/projects?limit=0").status_code == 422


def test_open_project(client: TestClient) -> None:
    project = create_project(client)
    response = client.get(f"/api/projects/{project['id']}")
    assert response.status_code == 200
    assert response.json() == project


def test_open_project_recreates_missing_folders(client: TestClient) -> None:
    project = create_project(client)
    shutil.rmtree(Path(project["workspace_path"]) / "exports")
    client.get(f"/api/projects/{project['id']}")
    assert (Path(project["workspace_path"]) / "exports").is_dir()


def test_missing_project_returns_404(client: TestClient) -> None:
    missing = "/api/projects/00000000-0000-0000-0000-000000000000"
    for response in (
        client.get(missing),
        client.patch(missing, json={"name": "x"}),
        client.delete(missing),
        client.get(f"{missing}/settings"),
        client.patch(f"{missing}/settings", json={}),
        client.get(f"{missing}/sessions"),
        client.post(f"{missing}/sessions", json={"name": "x"}),
    ):
        assert response.status_code == 404
        assert response.json() == {"detail": "Project not found"}


# Update


def test_rename_project_keeps_workspace(client: TestClient) -> None:
    project = create_project(client, description="Keep me")
    response = client.patch(f"/api/projects/{project['id']}", json={"name": "Sunrise Drive"})
    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "Sunrise Drive"
    assert body["description"] == "Keep me"
    # The folder is named after the id, so renaming never moves audio around.
    assert body["workspace_path"] == project["workspace_path"]
    assert read_metadata(body)["name"] == "Sunrise Drive"


def test_rename_rejects_null_or_empty_name(client: TestClient) -> None:
    project = create_project(client)
    url = f"/api/projects/{project['id']}"
    assert client.patch(url, json={"name": None}).status_code == 422
    assert client.patch(url, json={"name": "  "}).status_code == 422


def test_clear_description(client: TestClient) -> None:
    project = create_project(client, description="Old notes")
    body = client.patch(f"/api/projects/{project['id']}", json={"description": None}).json()
    assert body["description"] is None


# Settings


def test_read_settings(client: TestClient) -> None:
    project = create_project(client)
    response = client.get(f"/api/projects/{project['id']}/settings")
    assert response.status_code == 200
    assert response.json() == project["settings"]


def test_update_settings_is_partial(client: TestClient) -> None:
    project = create_project(client)
    url = f"/api/projects/{project['id']}/settings"
    response = client.patch(url, json={"target_lufs": -9.5, "ai_provider": "codex"})
    assert response.status_code == 200
    body = response.json()
    assert body["target_lufs"] == -9.5
    assert body["ai_provider"] == "codex"
    assert body["sample_rate"] == 48000
    assert client.get(url).json() == body
    assert read_metadata(project)["settings"]["target_lufs"] == -9.5


def test_update_settings_can_clear_optional_values(client: TestClient) -> None:
    project = create_project(client, settings={"ollama_model": "llama3.1:8b"})
    url = f"/api/projects/{project['id']}/settings"
    assert client.patch(url, json={"ollama_model": None}).json()["ollama_model"] is None
    # null for a required setting means "leave it alone".
    assert client.patch(url, json={"sample_rate": None}).json()["sample_rate"] == 48000


def test_update_settings_validates(client: TestClient) -> None:
    project = create_project(client)
    url = f"/api/projects/{project['id']}/settings"
    assert client.patch(url, json={"target_lufs": 3}).status_code == 422
    assert client.patch(url, json={"true_peak_ceiling_db": 1}).status_code == 422
    assert client.patch(url, json={"ai_provider": "cloud"}).status_code == 422
    assert client.patch(url, json={"nope": True}).status_code == 422


# Sessions


def test_create_session_uses_project_format_by_default(client: TestClient) -> None:
    project = create_project(client, settings={"sample_rate": 96000, "bit_depth": 32})
    url = f"/api/projects/{project['id']}/sessions"
    response = client.post(url, json={"name": "Radio edit", "tempo_bpm": 118})
    assert response.status_code == 201, response.text
    session = response.json()
    assert session["name"] == "Radio edit"
    assert session["sample_rate"] == 96000
    assert session["bit_depth"] == 32
    assert session["tempo_bpm"] == 118
    assert [s["name"] for s in client.get(url).json()] == ["Main mix", "Radio edit"]
    assert [s["name"] for s in read_metadata(project)["sessions"]] == ["Main mix", "Radio edit"]


def test_create_session_validates(client: TestClient) -> None:
    project = create_project(client)
    url = f"/api/projects/{project['id']}/sessions"
    assert client.post(url, json={"name": ""}).status_code == 422
    assert client.post(url, json={"name": "x", "tempo_bpm": 0}).status_code == 422


# Delete


def test_delete_project_moves_workspace_to_trash(client: TestClient) -> None:
    project = create_project(client)
    workspace = Path(project["workspace_path"])
    (workspace / "originals" / "kick.wav").write_bytes(b"RIFF")

    response = client.delete(f"/api/projects/{project['id']}")
    assert response.status_code == 204
    assert client.get(f"/api/projects/{project['id']}").status_code == 404
    assert not workspace.exists()

    trashed = list((settings.data_dir / "trash").iterdir())
    assert len(trashed) == 1
    assert trashed[0].name.startswith(project["id"])
    assert (trashed[0] / "originals" / "kick.wav").read_bytes() == b"RIFF"


def test_delete_project_removes_its_sessions(client: TestClient) -> None:
    project = create_project(client)
    client.delete(f"/api/projects/{project['id']}")
    engine = create_db_engine(settings.database_url)
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(AudioSession)) == 0
    engine.dispose()


def test_delete_project_without_workspace_folder(client: TestClient) -> None:
    project = create_project(client)
    shutil.rmtree(project["workspace_path"])
    assert client.delete(f"/api/projects/{project['id']}").status_code == 204


# Persistence


def test_projects_persist_across_restarts(client: TestClient) -> None:
    project = create_project(client, settings={"target_lufs": -10})
    client.patch(f"/api/projects/{project['id']}", json={"name": "Renamed"})

    # A brand new engine is what the next app start would use.
    engine = create_db_engine(settings.database_url)
    with Session(engine) as db:
        stored = db.get(Project, project["id"])
        assert stored is not None
        assert stored.name == "Renamed"
        assert stored.settings["target_lufs"] == -10
        assert [s.name for s in stored.sessions] == ["Main mix"]
    engine.dispose()
