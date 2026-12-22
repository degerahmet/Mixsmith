from typing import Literal

from pydantic import BaseModel


class HealthRead(BaseModel):
    status: Literal["ok", "error"]
    app: str
    version: str
    database: Literal["ok", "unavailable"]


class SystemInfo(BaseModel):
    app: str
    version: str
    environment: str
    data_dir: str
    projects_dir: str
    database: str
    # Optional: only files that the built-in decoders cannot read need it.
    ffmpeg_available: bool
