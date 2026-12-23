import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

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
    {
        "name": "separation",
        "description": "Optional local vocal separation into new tracks.",
    },
    {
        "name": "versions",
        "description": "Version history: every change to a session, restore, preview, compare.",
    },
    {
        "name": "feedback",
        "description": "Local feedback on replies and versions, and the Personal Sound Profile.",
    },
    {
        "name": "mastering",
        "description": "Adaptive mastering without an AI provider: chains, candidates, "
        "technical evaluation, reference comparison, and verified exports.",
    },
    {"name": "audio", "description": "What the audio engine supports."},
    {
        "name": "assistant",
        "description": "AI assistants (OpenAI Codex CLI in the cloud, Ollama on this machine), "
        "their settings, and per-project conversations. A message starts a run, "
        "which can be followed as server-sent events.",
    },
    {
        "name": "agent",
        "description": "Hybrid agent orchestration: routed local (Ollama) or advanced (Codex) "
        "planning, validated plans, deterministic execution, approval, and revert.",
    },
    {"name": "system", "description": "Version and local data locations."},
    {"name": "auth", "description": "Optional accounts (not used by the studio)."},
    {"name": "users", "description": "The current user."},
    {"name": "items", "description": "Example CRUD resource owned by the current user."},
    {"name": "health", "description": "Liveness, database check, and version."},
]


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    # Imported here so the orchestrator (threads, providers) is built only by a running server.
    from app.agents.orchestrator import get_orchestrator
    from app.agents.runtime import get_runtime
    from app.services import separations

    orchestrator = get_orchestrator()
    try:
        interrupted = orchestrator.recover()
        if interrupted:
            logger.warning("Marked %d interrupted agent execution(s) as failed", interrupted)
    except Exception:
        logger.exception("Could not check for interrupted agent executions")
    runtime = get_runtime()
    try:
        interrupted = runtime.recover()
        if interrupted:
            logger.warning("Marked %d interrupted assistant run(s) as failed", interrupted)
    except Exception:
        logger.exception("Could not check for interrupted assistant runs")
    yield
    separations.shutdown()
    runtime.shutdown()
    orchestrator.shutdown()


def create_app() -> FastAPI:
    if settings.secret_key == DEV_SECRET_KEY:
        logger.warning("Using the development SECRET_KEY. Set a real one before deploying.")

    app = FastAPI(
        title=APP_NAME,
        version=APP_VERSION,
        description="Local-first AI mixing and mastering studio.",
        openapi_tags=TAGS,
        lifespan=lifespan,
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
