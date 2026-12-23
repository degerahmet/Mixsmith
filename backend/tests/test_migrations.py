"""Migrations on a clean database and on one that already holds a project."""

import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

BACKEND = Path(__file__).resolve().parents[1]
BEFORE_HISTORY = "4caef54d2d18"


@pytest.fixture
def alembic(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'test.db'}")

    def run(*args: str) -> None:
        # A fresh process, because settings are read once at import.
        done = subprocess.run(
            [sys.executable, "-m", "alembic", *args], cwd=BACKEND, capture_output=True, text=True
        )
        assert done.returncode == 0, done.stderr

    return run


def seed(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    with engine.begin() as db:
        db.execute(
            text(
                "INSERT INTO projects (id, name, settings, workspace_dir) "
                "VALUES ('p1', 'Song', '{}', 'p1')"
            )
        )
        db.execute(
            text(
                "INSERT INTO audio_sessions (id, project_id, name, sample_rate, bit_depth) "
                "VALUES (1, 'p1', 'Main mix', 48000, 24)"
            )
        )
        for track in (1, 2):
            db.execute(
                text(
                    "INSERT INTO tracks (id, session_id, position, name, source_filename, "
                    "stored_filename, format, codec, sample_rate, channels, frames, "
                    "duration_seconds, file_size, sha256, effects) VALUES (:id, 1, :id, 'T', "
                    "'t.wav', 't' || :id || '.wav', 'wav', 'PCM_24', 48000, 1, 48000, 1.0, 9, "
                    "'x', '[]')"
                ),
                {"id": track},
            )
    engine.dispose()


def rows(tmp_path: Path, sql: str) -> list[tuple]:
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    with engine.begin() as db:
        result = db.execute(text(sql))
        found = [tuple(row) for row in result] if result.returns_rows else []
    engine.dispose()
    return found


def test_upgrade_and_downgrade_keep_existing_tracks(tmp_path: Path, alembic) -> None:
    alembic("upgrade", BEFORE_HISTORY)
    seed(tmp_path)

    alembic("upgrade", "head")
    alembic("check")
    assert rows(tmp_path, "SELECT id, session_id, stored_filename FROM tracks") == [
        (1, 1, "t1.wav"),
        (2, 1, "t2.wav"),
    ]

    # Deleted ids stay retired.
    rows(tmp_path, "DELETE FROM tracks WHERE id = 2")
    rows(
        tmp_path,
        "INSERT INTO tracks (session_id, position, name, source_filename, stored_filename, "
        "format, codec, sample_rate, channels, frames, duration_seconds, file_size, sha256, "
        "effects) SELECT session_id, 5, name, source_filename, 'new.wav', format, codec, "
        "sample_rate, channels, frames, duration_seconds, file_size, sha256, effects FROM tracks",
    )
    assert rows(tmp_path, "SELECT id FROM tracks ORDER BY id") == [(1,), (3,)]

    # Rebuilding audio_sessions must not cascade into its tracks.
    alembic("downgrade", BEFORE_HISTORY)
    assert rows(tmp_path, "SELECT count(*) FROM tracks") == [(2,)]
    alembic("upgrade", "head")
    assert rows(tmp_path, "SELECT count(*) FROM tracks") == [(2,)]
