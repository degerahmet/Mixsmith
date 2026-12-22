"""Database access for agent executions (``AgentExecution`` rows).

Every write is a short transaction of its own, so the API can read an execution while a
worker runs it, and a crash loses at most the last step's record.

Restart safety: an execution has a ``worker_pid``. When the API reads an execution that
claims to be active but whose worker process is gone (or is this process but the job is
not in this process's scheduler), it is marked FAILED with ``interrupted``. It is never
resumed automatically: if it was changing the session, the record says so and points to
``revert``.
"""

import os
from collections.abc import Callable
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agents.schemas import RESTING_STATES, ExecutionState
from app.db.types import utcnow
from app.models import AgentExecution


def get(db: Session, project_id: str, execution_id: str) -> AgentExecution | None:
    row = db.get(AgentExecution, execution_id)
    if row is None or row.project_id != project_id:
        return None
    return row


def list_for_project(
    db: Session, project_id: str, *, offset: int = 0, limit: int = 50
) -> tuple[list[AgentExecution], int]:
    total = db.scalar(
        select(func.count())
        .select_from(AgentExecution)
        .where(AgentExecution.project_id == project_id)
    )
    rows = list(
        db.scalars(
            select(AgentExecution)
            .where(AgentExecution.project_id == project_id)
            .order_by(AgentExecution.created_at.desc(), AgentExecution.id)
            .offset(offset)
            .limit(limit)
        )
    )
    return rows, int(total or 0)


def update(
    session_factory: Callable[[], Session], execution_id: str, **values: Any
) -> AgentExecution:
    """Set columns on one execution and commit. Returns a detached copy."""
    with session_factory() as db:
        row = db.get(AgentExecution, execution_id)
        if row is None:
            raise LookupError(execution_id)
        for key, value in values.items():
            setattr(row, key, value)
        row.updated_at = utcnow()
        db.commit()
        db.refresh(row)
        db.expunge(row)
        return row


def load(session_factory: Callable[[], Session], execution_id: str) -> AgentExecution:
    with session_factory() as db:
        row = db.get(AgentExecution, execution_id)
        if row is None:
            raise LookupError(execution_id)
        db.expunge(row)
        return row


def worker_gone(row: AgentExecution, is_local_job_active: Callable[[str], bool]) -> bool:
    """True if no process can still be running this execution."""
    if ExecutionState(row.state) in RESTING_STATES:
        return False
    pid = row.worker_pid
    if pid is None or pid == os.getpid():
        return not is_local_job_active(row.id)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    return False


def interrupted_error(row: AgentExecution) -> dict[str, Any]:
    changed = any(step.get("changes_session") for step in row.steps or [])
    message = "The execution was interrupted (the server stopped or restarted) and was not resumed."
    if changed:
        message += (
            " It had already changed the session; check the session, and revert the execution "
            "if you do not want those changes."
        )
    return {"code": "interrupted", "message": message, "retryable": True, "details": {}}


def mark_interrupted(db: Session, row: AgentExecution) -> AgentExecution:
    row.state = ExecutionState.FAILED.value
    row.error = interrupted_error(row)
    row.finished_at = utcnow()
    db.commit()
    db.refresh(row)
    return row


def recover_interrupted(
    session_factory: Callable[[], Session], is_local_job_active: Callable[[str], bool]
) -> int:
    """Mark every execution whose worker is gone as interrupted. Returns how many."""
    count = 0
    with session_factory() as db:
        active = [s.value for s in ExecutionState if s not in RESTING_STATES]
        rows = list(db.scalars(select(AgentExecution).where(AgentExecution.state.in_(active))))
        for row in rows:
            if worker_gone(row, is_local_job_active):
                mark_interrupted(db, row)
                count += 1
    return count
