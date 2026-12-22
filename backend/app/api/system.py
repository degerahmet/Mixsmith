from fastapi import APIRouter
from sqlalchemy.engine import make_url

from app.audio import io
from app.core.config import APP_NAME, APP_VERSION, settings
from app.schemas.system import SystemInfo

router = APIRouter(prefix="/system", tags=["system"])


@router.get("", response_model=SystemInfo, summary="Version and where Mixsmith keeps its data")
def system_info() -> SystemInfo:
    return SystemInfo(
        app=APP_NAME,
        version=APP_VERSION,
        environment=settings.environment,
        data_dir=str(settings.data_dir),
        projects_dir=str(settings.projects_dir),
        # Never echo credentials: show only the backend name and, for SQLite, the file.
        database=make_url(settings.database_url).render_as_string(hide_password=True),
        ffmpeg_available=io.ffmpeg_path() is not None,
    )
