from fastapi import APIRouter

from app.api import (
    agent,
    assistant,
    audio,
    auth,
    feedback,
    imports,
    items,
    mastering,
    projects,
    renders,
    revisions,
    separations,
    structure,
    system,
    tracks,
    users,
)

api_router = APIRouter(prefix="/api")
api_router.include_router(projects.router)
api_router.include_router(imports.router)
api_router.include_router(tracks.router)
api_router.include_router(structure.router)
api_router.include_router(renders.router)
api_router.include_router(separations.router)
api_router.include_router(revisions.router)
api_router.include_router(feedback.router)
api_router.include_router(mastering.router)
api_router.include_router(audio.router)
api_router.include_router(assistant.router)
api_router.include_router(agent.router)
api_router.include_router(system.router)
# Optional accounts and the example resource from the starter kit. The studio does not use them.
api_router.include_router(auth.router)
api_router.include_router(users.router)
api_router.include_router(items.router)
