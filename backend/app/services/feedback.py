"""Like and dislike feedback on assistant replies, renders, and versions. Local only."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AgentMessage, AudioSession, Feedback, Project, Render, SessionRevision
from app.schemas.feedback import FeedbackWrite, TargetType
from app.services import conversations


class FeedbackTargetError(LookupError):
    """The reply, render, or version is not part of the project."""


def _find(db: Session, project: Project, target_type: str, target_id: str) -> Feedback | None:
    return db.scalar(
        select(Feedback).where(
            Feedback.project_id == project.id,
            Feedback.target_type == target_type,
            Feedback.target_id == target_id,
        )
    )


def _context(
    db: Session, project: Project, target_type: TargetType, target_id: str, payload: FeedbackWrite
) -> dict[str, str | None]:
    """Check that the target belongs to the project, and link the feedback to its version."""
    if target_type == "message":
        if payload.conversation_id is None:
            raise FeedbackTargetError("Give the conversation the reply belongs to")
        try:
            conversation = conversations.get(db, project, payload.conversation_id)
        except conversations.ConversationNotFoundError as exc:
            raise FeedbackTargetError("Conversation not found") from exc
        message = db.get(AgentMessage, target_id)
        if (
            message is None
            or message.conversation_id != conversation.id
            or message.role != "assistant"
        ):
            raise FeedbackTargetError("Reply not found")
        return {
            "conversation_id": conversation.id,
            "revision_id": None,
            "execution_id": message.run_id,
        }
    if target_type == "render":
        render = db.scalar(
            select(Render)
            .join(AudioSession)
            .where(Render.id == target_id, AudioSession.project_id == project.id)
        )
        if render is None:
            raise FeedbackTargetError("Render not found")
        revision = db.get(SessionRevision, render.revision_id) if render.revision_id else None
    else:
        revision = db.scalar(
            select(SessionRevision)
            .join(AudioSession, SessionRevision.session_id == AudioSession.id)
            .where(SessionRevision.id == target_id, AudioSession.project_id == project.id)
        )
        if revision is None:
            raise FeedbackTargetError("Version not found")
    return {
        "conversation_id": None,
        "revision_id": revision.id if revision else None,
        "execution_id": revision.execution_id if revision else None,
    }


def save(
    db: Session, project: Project, target_type: TargetType, target_id: str, payload: FeedbackWrite
) -> Feedback:
    """Create or replace the feedback on one target. Safe to repeat."""
    context = _context(db, project, target_type, target_id, payload)
    row = _find(db, project, target_type, target_id)
    if row is None:
        row = Feedback(project_id=project.id, target_type=target_type, target_id=target_id)
        db.add(row)
    for name, value in context.items():
        setattr(row, name, value)
    row.rating = payload.rating
    row.kind = payload.kind
    row.comment = payload.comment
    row.wishes = list(payload.wishes)
    db.commit()
    db.refresh(row)
    return row


def list_feedback(db: Session, project: Project) -> list[Feedback]:
    return list(
        db.scalars(
            select(Feedback)
            .where(Feedback.project_id == project.id)
            .order_by(Feedback.created_at.desc(), Feedback.id)
        )
    )


def delete(db: Session, project: Project, target_type: TargetType, target_id: str) -> bool:
    row = _find(db, project, target_type, target_id)
    if row is None:
        return False
    db.delete(row)
    db.commit()
    return True
