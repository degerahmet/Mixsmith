"""Feedback on replies and versions, and the Personal Sound Profile. All of it stays local."""

from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Path, Response, status

from app.api.projects import get_project
from app.core.deps import SessionDep
from app.models import Feedback
from app.schemas.feedback import (
    FeedbackRead,
    FeedbackWrite,
    PreferenceWrite,
    SoundProfile,
    SuggestionDecision,
    TargetType,
)
from app.services import feedback, preferences

router = APIRouter(tags=["feedback"])

NOT_FOUND: dict[int | str, dict[str, Any]] = {404: {"description": "Not found"}}
TargetId = Annotated[str, Path(max_length=64)]


@router.get(
    "/projects/{project_id}/feedback",
    response_model=list[FeedbackRead],
    summary="A project's feedback, newest first",
    responses=NOT_FOUND,
)
def list_feedback(project_id: str, db: SessionDep) -> list[Feedback]:
    return feedback.list_feedback(db, get_project(db, project_id))


@router.put(
    "/projects/{project_id}/feedback/{target_type}/{target_id}",
    response_model=FeedbackRead,
    summary="Like or dislike a reply, render, or version (replaces earlier feedback on it)",
    responses=NOT_FOUND,
)
def save_feedback(
    project_id: str,
    target_type: TargetType,
    target_id: TargetId,
    payload: FeedbackWrite,
    db: SessionDep,
) -> Feedback:
    project = get_project(db, project_id)
    try:
        return feedback.save(db, project, target_type, target_id, payload)
    except feedback.FeedbackTargetError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc


@router.delete(
    "/projects/{project_id}/feedback/{target_type}/{target_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete feedback",
    responses=NOT_FOUND,
)
def delete_feedback(
    project_id: str, target_type: TargetType, target_id: TargetId, db: SessionDep
) -> Response:
    if not feedback.delete(db, get_project(db, project_id), target_type, target_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "There is no feedback on this")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# Personal Sound Profile


def _profile(db: SessionDep) -> SoundProfile:
    return SoundProfile(
        preferences=preferences.confirmed(db), suggestions=preferences.suggestions(db)
    )


@router.get("/preferences", response_model=SoundProfile, summary="The Personal Sound Profile")
def read_profile(db: SessionDep) -> SoundProfile:
    return _profile(db)


@router.put("/preferences", response_model=SoundProfile, summary="Set one preference")
def save_preference(payload: PreferenceWrite, db: SessionDep) -> SoundProfile:
    if payload.project_id is not None:
        get_project(db, payload.project_id)
    preferences.save(db, payload)
    return _profile(db)


@router.delete("/preferences", response_model=SoundProfile, summary="Reset the profile")
def reset_profile(db: SessionDep) -> SoundProfile:
    preferences.reset(db)
    return _profile(db)


@router.delete(
    "/preferences/{preference_id}",
    response_model=SoundProfile,
    summary="Delete one preference",
    responses=NOT_FOUND,
)
def delete_preference(preference_id: int, db: SessionDep) -> SoundProfile:
    if not preferences.remove(db, preference_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Preference not found")
    return _profile(db)


@router.post(
    "/preferences/suggestions",
    response_model=SoundProfile,
    summary="Confirm or turn down a suggested preference",
    responses=NOT_FOUND,
)
def decide_suggestion(payload: SuggestionDecision, db: SessionDep) -> SoundProfile:
    for suggestion in preferences.suggestions(db):
        if (
            suggestion.scope == payload.scope
            and suggestion.project_id == payload.project_id
            and suggestion.dimension == payload.dimension
        ):
            preferences.decide(db, suggestion, confirm=payload.confirm)
            return _profile(db)
    raise HTTPException(status.HTTP_404_NOT_FOUND, "This suggestion no longer applies")
