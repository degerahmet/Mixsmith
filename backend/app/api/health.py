from fastapi import APIRouter, status
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import APP_NAME, APP_VERSION
from app.core.deps import SessionDep
from app.schemas.system import HealthRead

router = APIRouter(tags=["health"])


@router.get(
    "/health",
    response_model=HealthRead,
    summary="Check that the API and the database are reachable, and report the version",
    responses={503: {"description": "Database is unavailable", "model": HealthRead}},
)
def health(db: SessionDep) -> JSONResponse:
    body = HealthRead(status="ok", app=APP_NAME, version=APP_VERSION, database="ok")
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError:
        body.status, body.database = "error", "unavailable"
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, content=body.model_dump()
        )
    return JSONResponse(body.model_dump())
