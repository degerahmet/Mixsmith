"""Structured execution events: stored in SQLite, and announced to waiting readers.

Every event is a row in ``agent_execution_events`` with a per-execution sequence number,
so a client can read "everything after seq N" at any time, also after a restart. The
in-memory condition lets ``wait_for`` block until a new event arrives, which is what a
long-poll endpoint (and, in Phase 7, an SSE stream) needs.

Events carry decision summaries, tools, validated parameters, measurements, and
outcomes. They never carry model reasoning, credentials, or audio: ``redact`` drops
secret-looking keys and shortens long values before anything is stored.
"""

import logging
import threading
from collections.abc import Callable
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agents.schemas import EventType, ExecutionEvent, ExecutionProvider, ExecutionState
from app.db.types import utcnow
from app.models import AgentExecutionEvent

logger = logging.getLogger(__name__)

SECRET_KEYS = ("token", "secret", "password", "api_key", "apikey", "authorization", "cookie")
MAX_STRING = 2000
MAX_ITEMS = 50


def redact(value: Any, depth: int = 0) -> Any:
    if depth > 6:
        return "...[nested]"
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in list(value.items())[:MAX_ITEMS]:
            name = str(key)
            # Numbers are counts ("output_tokens"), not secrets; None is an unknown count.
            if any(s in name.lower() for s in SECRET_KEYS) and not isinstance(
                item, int | float | None
            ):
                out[name] = "[redacted]"
            else:
                out[name] = redact(item, depth + 1)
        return out
    if isinstance(value, list | tuple):
        items = [redact(item, depth + 1) for item in list(value)[:MAX_ITEMS]]
        if len(value) > MAX_ITEMS:
            items.append(f"...[{len(value) - MAX_ITEMS} more]")
        return items
    if isinstance(value, bytes):
        return f"[{len(value)} bytes]"
    if isinstance(value, str) and len(value) > MAX_STRING:
        return value[:MAX_STRING] + "...[shortened]"
    return value


def to_event(row: AgentExecutionEvent, project_id: str) -> ExecutionEvent:
    return ExecutionEvent(
        seq=row.seq,
        type=row.type,
        execution_id=row.execution_id,
        project_id=project_id,
        state=ExecutionState(row.state),
        message=row.message,
        provider=row.provider,
        model=row.model,
        tool=row.tool,
        duration_ms=row.duration_ms,
        progress=row.progress,
        data=row.data or {},
        timestamp=row.created_at,
    )


class EventRecorder:
    def __init__(self, session_factory: Callable[[], Session]) -> None:
        self._session_factory = session_factory
        self._cond = threading.Condition()
        self._latest: dict[str, int] = {}
        self._lock = threading.Lock()

    def emit(
        self,
        execution_id: str,
        project_id: str,
        type: EventType,
        state: ExecutionState,
        message: str,
        *,
        provider: ExecutionProvider | None = None,
        model: str | None = None,
        tool: str | None = None,
        duration_ms: float | None = None,
        progress: float | None = None,
        data: dict[str, Any] | None = None,
    ) -> ExecutionEvent | None:
        """Store an event. Never raises: losing an event must not fail an execution."""
        try:
            with self._lock, self._session_factory() as db:
                seq = (
                    db.scalar(
                        select(func.max(AgentExecutionEvent.seq)).where(
                            AgentExecutionEvent.execution_id == execution_id
                        )
                    )
                    or 0
                ) + 1
                row = AgentExecutionEvent(
                    execution_id=execution_id,
                    seq=seq,
                    type=type,
                    state=state.value,
                    message=message[:MAX_STRING],
                    provider=provider,
                    model=model,
                    tool=tool,
                    duration_ms=round(duration_ms, 3) if duration_ms is not None else None,
                    progress=progress,
                    data=redact(data or {}),
                    created_at=utcnow(),
                )
                db.add(row)
                db.commit()
                event = to_event(row, project_id)
        except Exception:
            logger.exception("Could not record event %s of execution %s", type, execution_id)
            return None
        with self._cond:
            self._latest[execution_id] = seq
            self._cond.notify_all()
        logger.debug("%s %s %s", execution_id, type, message)
        return event

    def list(
        self, db: Session, execution_id: str, project_id: str, after: int = 0, limit: int = 500
    ) -> list[ExecutionEvent]:
        rows = db.scalars(
            select(AgentExecutionEvent)
            .where(
                AgentExecutionEvent.execution_id == execution_id, AgentExecutionEvent.seq > after
            )
            .order_by(AgentExecutionEvent.seq)
            .limit(limit)
        )
        return [to_event(row, project_id) for row in rows]

    def wait_for(self, execution_id: str, after: int, timeout: float) -> bool:
        """Block until an event with seq > ``after`` was recorded in this process, or the
        timeout passes. Returns True if one is known to exist."""
        with self._cond:
            return self._cond.wait_for(
                lambda: self._latest.get(execution_id, 0) > after, timeout=timeout
            )
