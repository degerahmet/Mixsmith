"""Settings that need more than a default value."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import DEV_SECRET_KEY, Settings


def test_a_missing_secret_key_file_is_created_once(tmp_path: Path) -> None:
    file = tmp_path / "data" / "secret_key"
    values = {"environment": "production", "secret_key": DEV_SECRET_KEY, "secret_key_file": file}
    first = Settings(**values)
    assert len(first.secret_key) >= 32
    assert file.stat().st_mode & 0o077 == 0
    assert Settings(**values).secret_key == first.secret_key
    # A key that is set wins over the file.
    assert Settings(**{**values, "secret_key": "x" * 40}).secret_key == "x" * 40


def test_production_needs_a_secret_key() -> None:
    with pytest.raises(ValidationError, match="SECRET_KEY must be set"):
        Settings(environment="production", secret_key=DEV_SECRET_KEY)
