from fastapi import APIRouter

from app.api import auth, items, projects, system, users

api_router = APIRouter(prefix="/api")
api_router.include_router(projects.router)
api_router.include_router(system.router)
# Optional accounts and the example resource from the starter kit. The studio does not use them.
api_router.include_router(auth.router)
api_router.include_router(users.router)
api_router.include_router(items.router)
