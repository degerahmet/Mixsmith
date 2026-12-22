"""A small priority queue of agent executions, run on worker threads in this process.

No broker and no extra process: a heap, a condition variable, and as many daemon
threads as the hardware profile allows executions at once (one on ``low_memory``).
Executions spend most of their time waiting on a model or on audio work that releases
the GIL, so threads are enough; the heavy stages inside an execution are limited
separately by the ``ResourceManager``.

Jobs are keyed by execution id. A queued job can be removed; a running job is stopped
through its ``CancelToken``. Nothing here is persisted: after a restart, executions that
were queued or running are marked interrupted by the orchestrator, never re-run.
"""

import heapq
import itertools
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from app.agents.base import CancelToken
from app.agents.schemas import Priority

logger = logging.getLogger(__name__)

PRIORITY_ORDER: dict[Priority, int] = {"high": 0, "normal": 1, "low": 2}

JobState = Literal["queued", "running", "completed", "failed", "cancelled"]


@dataclass(order=True)
class _Entry:
    rank: int
    seq: int
    job_id: str = field(compare=False)


@dataclass
class Job:
    job_id: str
    priority: Priority
    fn: Callable[[CancelToken], None]
    token: CancelToken
    state: JobState = "queued"
    queued_at: float = field(default_factory=time.monotonic)
    started_at: float | None = None
    finished_at: float | None = None
    done: threading.Event = field(default_factory=threading.Event)

    @property
    def wait_seconds(self) -> float | None:
        if self.started_at is None:
            return None
        return self.started_at - self.queued_at


class ExecutionScheduler:
    def __init__(self, workers: int = 1, name: str = "mixsmith-agent") -> None:
        self._workers = max(1, workers)
        self._name = name
        self._cond = threading.Condition()
        self._heap: list[_Entry] = []
        self._jobs: dict[str, Job] = {}
        self._threads: list[threading.Thread] = []
        self._seq = itertools.count()
        self._stopping = False
        self._totals = {"completed": 0, "failed": 0, "cancelled": 0}

    # Workers

    def _ensure_workers(self) -> None:
        alive = [t for t in self._threads if t.is_alive()]
        self._threads = alive
        while len(self._threads) < self._workers:
            thread = threading.Thread(
                target=self._work, name=f"{self._name}-{len(self._threads) + 1}", daemon=True
            )
            self._threads.append(thread)
            thread.start()

    def resize(self, workers: int) -> None:
        """Change how many executions may run at once. Extra workers stop when idle."""
        with self._cond:
            self._workers = max(1, workers)
            if self._heap:
                self._ensure_workers()
            self._cond.notify_all()

    def _work(self) -> None:
        while True:
            with self._cond:
                while not self._heap and not self._stopping:
                    if not self._cond.wait(timeout=30):
                        break
                running = sum(1 for j in self._jobs.values() if j.state == "running")
                if self._stopping or not self._heap or running >= self._workers:
                    if threading.current_thread() in self._threads:
                        self._threads.remove(threading.current_thread())
                    return
                entry = heapq.heappop(self._heap)
                job = self._jobs.get(entry.job_id)
                if job is None or job.state != "queued":
                    continue
                job.state = "running"
                job.started_at = time.monotonic()
            try:
                job.fn(job.token)
                final: JobState = "cancelled" if job.token.cancelled else "completed"
            except Exception:
                logger.exception("Agent execution %s failed", job.job_id)
                final = "failed"
            with self._cond:
                job.state = final
                job.finished_at = time.monotonic()
                self._totals[final] += 1
                job.done.set()
                self._forget_finished()
                self._cond.notify_all()

    def _forget_finished(self, keep: int = 200) -> None:
        finished = [j for j in self._jobs.values() if j.done.is_set()]
        for job in sorted(finished, key=lambda j: j.finished_at or 0)[:-keep]:
            self._jobs.pop(job.job_id, None)

    # Public API

    def submit(
        self,
        job_id: str,
        fn: Callable[[CancelToken], None],
        priority: Priority = "normal",
        token: CancelToken | None = None,
    ) -> Job:
        with self._cond:
            existing = self._jobs.get(job_id)
            if existing is not None and not existing.done.is_set():
                raise ValueError(f"Job {job_id} is already queued or running")
            self._stopping = False
            job = Job(job_id=job_id, priority=priority, fn=fn, token=token or CancelToken())
            self._jobs[job_id] = job
            heapq.heappush(self._heap, _Entry(PRIORITY_ORDER[priority], next(self._seq), job_id))
            self._ensure_workers()
            self._cond.notify()
            return job

    def cancel(self, job_id: str) -> Literal["dequeued", "signalled", "unknown"]:
        with self._cond:
            job = self._jobs.get(job_id)
            if job is None or job.done.is_set():
                return "unknown"
            if job.state == "queued":
                job.state = "cancelled"
                job.token.cancel("user")
                job.finished_at = time.monotonic()
                self._totals["cancelled"] += 1
                job.done.set()
                self._heap = [e for e in self._heap if e.job_id != job_id]
                heapq.heapify(self._heap)
                return "dequeued"
        job.token.cancel("user")
        return "signalled"

    def get(self, job_id: str) -> Job | None:
        with self._cond:
            return self._jobs.get(job_id)

    def is_active(self, job_id: str) -> bool:
        job = self.get(job_id)
        return job is not None and not job.done.is_set()

    def queue_position(self, job_id: str) -> int | None:
        with self._cond:
            ordered = sorted(self._heap)
            for position, entry in enumerate(ordered, start=1):
                if entry.job_id == job_id:
                    return position
        return None

    def wait(self, job_id: str, timeout: float | None = None) -> bool:
        job = self.get(job_id)
        return True if job is None else job.done.wait(timeout)

    def status(self) -> dict[str, Any]:
        with self._cond:
            queued = [
                {"id": e.job_id, "priority": self._jobs[e.job_id].priority}
                for e in sorted(self._heap)
                if e.job_id in self._jobs and self._jobs[e.job_id].state == "queued"
            ]
            running = [
                {
                    "id": j.job_id,
                    "priority": j.priority,
                    "waited_seconds": round(j.wait_seconds or 0.0, 3),
                }
                for j in self._jobs.values()
                if j.state == "running"
            ]
            return {
                "workers": self._workers,
                "queued": queued,
                "running": running,
                "totals": dict(self._totals),
            }

    def shutdown(self, timeout: float = 5.0) -> None:
        """Cancel everything and stop the workers (application shutdown, tests)."""
        with self._cond:
            self._stopping = True
            jobs = [j for j in self._jobs.values() if not j.done.is_set()]
            self._heap.clear()
            for job in jobs:
                if job.state == "queued":
                    job.state = "cancelled"
                    job.done.set()
            self._cond.notify_all()
        for job in jobs:
            job.token.cancel("user")
        deadline = time.monotonic() + timeout
        for thread in list(self._threads):
            thread.join(max(0.0, deadline - time.monotonic()))
        with self._cond:
            self._threads = [t for t in self._threads if t.is_alive()]
