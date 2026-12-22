"""Numbered events of assistant runs, for live streaming and later reading.

While a run is active, and for a while after, all its events are in memory, text deltas
included. Everything except deltas is also a row in ``agent_run_events``, so a client that
reconnects after a restart still gets the run's history (``message.completed`` has the
full text the deltas carried). ``seq`` numbers never repeat within a run: a client that
saw event N asks for "after N" and gets each later event once.
"""

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.events import redact
from app.db.types import utcnow
from app.models import AgentRunEvent
from app.schemas.assistant import RunEvent

logger = logging.getLogger(__name__)

# Text tokens arriving within this time are sent as one delta.
DELTA_SECONDS = 0.04
KEEP_FINISHED_RUNS = 20


class RunEventLog:
    """The events of one active run. Written by its worker thread only."""

    def __init__(self, run_id: str, session_factory: Callable[[], Session]) -> None:
        self.run_id = run_id
        self._session_factory = session_factory
        self._lock = threading.Lock()
        self._events: list[RunEvent] = []
        self._seq = 0
        self._text: list[str] = []
        self._text_since = 0.0
        self.closed = False

    def emit(self, type: str, data: dict[str, Any] | None = None, *, store: bool = True) -> None:
        self.flush()
        # The assistant's own text is shown in full; everything else is cleaned.
        clean = dict(data or {}) if type == "message.completed" else redact(data or {})
        self._append(type, clean, store=store)

    def delta(self, text: str) -> None:
        now = time.monotonic()
        if not self._text:
            self._text_since = now
        self._text.append(text)
        if now - self._text_since >= DELTA_SECONDS or not self._events_have_delta():
            self.flush()

    def flush(self) -> None:
        if self._text:
            text, self._text = "".join(self._text), []
            self._append("message.delta", {"text": text}, store=False)

    def close(self) -> None:
        self.flush()
        self.closed = True

    def after(self, seq: int) -> list[RunEvent]:
        with self._lock:
            # Sequence numbers are 1, 2, 3, ..., so they are also positions.
            return self._events[max(seq, 0) :]

    def _events_have_delta(self) -> bool:
        return bool(self._events) and self._events[-1].type == "message.delta"

    def _append(self, type: str, data: dict[str, Any], *, store: bool) -> None:
        with self._lock:
            self._seq += 1
            event = RunEvent(
                run_id=self.run_id, seq=self._seq, type=type, data=data, created_at=utcnow()
            )
        if store:
            # Losing a stored event must not fail the run.
            try:
                with self._session_factory() as db:
                    db.add(
                        AgentRunEvent(
                            run_id=self.run_id,
                            seq=event.seq,
                            type=type,
                            data=data,
                            created_at=event.created_at,
                        )
                    )
                    db.commit()
            except Exception:
                logger.exception("Could not store event %s of run %s", type, self.run_id)
        with self._lock:
            self._events.append(event)


class RunEventHub:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._logs: dict[str, RunEventLog] = {}

    def open(self, run_id: str, session_factory: Callable[[], Session]) -> RunEventLog:
        log = RunEventLog(run_id, session_factory)
        with self._lock:
            finished = [key for key, value in self._logs.items() if value.closed]
            for key in finished[: max(0, len(finished) - KEEP_FINISHED_RUNS)]:
                del self._logs[key]
            self._logs[run_id] = log
        return log

    def get(self, run_id: str) -> RunEventLog | None:
        with self._lock:
            return self._logs.get(run_id)


def stored_events(db: Session, run_id: str, after: int = 0) -> list[RunEvent]:
    rows = db.scalars(
        select(AgentRunEvent)
        .where(AgentRunEvent.run_id == run_id, AgentRunEvent.seq > after)
        .order_by(AgentRunEvent.seq)
    )
    return [
        RunEvent(
            run_id=row.run_id, seq=row.seq, type=row.type, data=row.data, created_at=row.created_at
        )
        for row in rows
    ]
