"""Test setup: a throwaway data folder, a fresh schema per run, and empty tables per test.

DATA_DIR and DATABASE_URL point at a temporary folder before the app is imported, so
tests never touch your real projects. Set TEST_DATABASE_URL to run against another database.
"""

import os
import shutil
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path

TEST_DATA_DIR = Path(tempfile.mkdtemp(prefix="mixsmith-test-"))
os.environ["DATA_DIR"] = str(TEST_DATA_DIR)
os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL", f"sqlite:///{TEST_DATA_DIR / 'test.db'}"
)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy.orm import Session, sessionmaker  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.core.deps import get_db  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.session import create_db_engine  # noqa: E402
from app.main import app  # noqa: E402

AuthHeaders = dict[str, str]

# Fixtures of the agent orchestration tests (fakes, orchestrator, studio).
pytest_plugins = ["tests.agent_helpers"]

engine = create_db_engine(settings.database_url)
TestingSession = sessionmaker(bind=engine, expire_on_commit=False)


@pytest.fixture(scope="session", autouse=True)
def schema() -> Iterator[None]:
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)
    engine.dispose()
    shutil.rmtree(TEST_DATA_DIR, ignore_errors=True)


@pytest.fixture(autouse=True)
def clean_state() -> Iterator[None]:
    yield
    with engine.begin() as conn:
        for table in reversed(Base.metadata.sorted_tables):
            conn.execute(table.delete())
    for folder in (
        settings.projects_dir,
        settings.data_dir / "trash",
        settings.data_dir / "imports",
    ):
        shutil.rmtree(folder, ignore_errors=True)


@pytest.fixture
def client() -> Iterator[TestClient]:
    def override_get_db() -> Iterator[Session]:
        with TestingSession() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def make_user(client: TestClient) -> Callable[[str, str], AuthHeaders]:
    """Register a user, log in, and return Authorization headers for them."""

    def _make_user(email: str, password: str = "correct-horse-battery") -> AuthHeaders:
        response = client.post("/api/auth/register", json={"email": email, "password": password})
        assert response.status_code == 201, response.text
        response = client.post("/api/auth/login", data={"username": email, "password": password})
        assert response.status_code == 200, response.text
        return {"Authorization": f"Bearer {response.json()['access_token']}"}

    return _make_user


@pytest.fixture
def auth_headers(make_user: Callable[[str], AuthHeaders]) -> AuthHeaders:
    return make_user("alice@example.com")
