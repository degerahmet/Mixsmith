import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import api_router, health
from app.core.config import APP_NAME, APP_VERSION, DEV_SECRET_KEY, settings
from app.core.errors import register_error_handlers

logger = logging.getLogger(__name__)

TAGS = [
    {
        "name": "projects",
        "description": "Mixing projects, their settings, sessions, and workspaces.",
    },
    {
        "name": "tracks",
        "description": "Imported audio and stems: alignment, mixer settings, effect chains, "
        "the master bus, waveforms, and analysis.",
    },
    {"name": "renders", "description": "Offline mixdowns to previews/ and exports/."},
    {"name": "audio", "description": "What the audio engine supports."},
    {"name": "system", "description": "Version and local data locations."},
    {"name": "auth", "description": "Optional accounts (not used by the studio)."},
    {"name": "users", "description": "The current user."},
    {"name": "items", "description": "Example CRUD resource owned by the current user."},
    {"name": "health", "description": "Liveness, database check, and version."},
]


def create_app() -> FastAPI:
    if settings.secret_key == DEV_SECRET_KEY:
        logger.warning("Using the development SECRET_KEY. Set a real one before deploying.")

    app = FastAPI(
        title=APP_NAME,
        version=APP_VERSION,
        description="Local-first AI mixing and mastering studio.",
        openapi_tags=TAGS,
    )
    # Tokens travel in the Authorization header, not cookies, so credentials stay off.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    register_error_handlers(app)
    app.include_router(health.router)
    app.include_router(api_router)
    return app


app = create_app()
