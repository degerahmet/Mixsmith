from fastapi.testclient import TestClient

from app import __version__


def test_health_checks_database_and_reports_version(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "app": "Mixsmith",
        "version": __version__,
        "database": "ok",
    }


def test_system_info_reports_local_data_locations(client: TestClient) -> None:
    from app.core.config import settings

    response = client.get("/api/system")
    assert response.status_code == 200
    body = response.json()
    assert body["version"] == __version__
    assert body["data_dir"] == str(settings.data_dir)
    assert body["projects_dir"] == str(settings.projects_dir)
    assert body["database"].startswith("sqlite:///")
