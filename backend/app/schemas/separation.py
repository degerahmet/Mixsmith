"""Response models for vocal separation."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

SeparationStatus = Literal["queued", "running", "done", "failed", "cancelled"]


class SeparationSupport(BaseModel):
    available: bool
    # What is missing, and the command that installs it (run in the Mixsmith folder).
    problem: str | None
    setup_command: str
    # The setup is fetching the model right now, so waiting is enough.
    downloading: bool
    model: str
    model_license: str
    model_source: str
    download_bytes: int
    max_seconds: int


class SeparationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    session_id: int
    track_id: int | None
    track_name: str
    status: SeparationStatus
    progress: float | None
    model: str
    error: str | None
    vocals_track_id: int | None
    instrumental_track_id: int | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
