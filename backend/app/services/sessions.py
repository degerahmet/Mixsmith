"""Session revisions: optimistic locking for edits to a session.

Every change to a session, its tracks, or its master bus bumps ``AudioSession.revision``
in the same transaction as the change. A writer that passes the revision it last read
(the MCP tools always do) gets a ``RevisionConflictError`` when someone else changed the
session in between, instead of silently overwriting their edit.

The check and the bump are one ``UPDATE ... WHERE revision = :expected``, so two writers
can never both succeed from the same revision, even from different processes: SQLite
serializes writers, and the losing UPDATE matches no row.
"""

from sqlalchemy import select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import set_committed_value

from app.db.types import utcnow
from app.models import AudioSession
from app.services import history


class RevisionConflictError(Exception):
    """The session changed since the caller read it."""

    def __init__(self, session_id: int, expected: int, current: int | None) -> None:
        self.session_id = session_id
        self.expected = expected
        self.current = current
        super().__init__(
            f"Session {session_id} is at revision {current}, not {expected}: it changed "
            "since you read it. Read it again, then retry with the current revision."
        )


def current_revision(db: Session, session_id: int) -> int | None:
    return db.scalar(select(AudioSession.revision).where(AudioSession.id == session_id))


def check_revision(db: Session, session: AudioSession, expected: int | None) -> None:
    """Raise if ``expected`` is given and is not the session's revision. Changes nothing."""
    if expected is None:
        return
    current = current_revision(db, session.id)
    if current != expected:
        raise RevisionConflictError(session.id, expected, current)


def bump_revision(db: Session, session: AudioSession, expected: int | None = None) -> int:
    """Increment the revision inside the caller's transaction and return the new value.

    Call it before (or with) the change, then commit both together. With ``expected``
    set, the bump only happens if the revision still matches; otherwise the transaction
    is rolled back and ``RevisionConflictError`` is raised.

    The state left by the transaction is added to the session's version history when it
    commits (see ``app.services.history``).
    """
    history.ensure_baseline(db, session.id)
    stmt = update(AudioSession).where(AudioSession.id == session.id)
    if expected is not None:
        stmt = stmt.where(AudioSession.revision == expected)
    stmt = (
        stmt.values(revision=AudioSession.revision + 1, updated_at=utcnow())
        .returning(AudioSession.revision)
        .execution_options(synchronize_session=False)
    )
    try:
        new = db.scalar(stmt)
    except OperationalError as exc:
        # Another process committed a write after this transaction started reading
        # (SQLite reports the database as locked or busy): the session may have changed.
        db.rollback()
        if expected is None:
            raise
        raise RevisionConflictError(session.id, expected, current_revision(db, session.id)) from exc
    if new is None:
        db.rollback()
        assert expected is not None
        raise RevisionConflictError(session.id, expected, current_revision(db, session.id))
    set_committed_value(session, "revision", new)
    history.mark_changed(db, session.id, new)
    return new
