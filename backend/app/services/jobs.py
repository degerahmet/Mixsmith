"""Background work for CPU-heavy audio jobs, kept off the FastAPI event loop.

A small thread pool inside the backend process: no broker, no extra service. Pedalboard,
NumPy, SciPy, and libsndfile release the GIL while they crunch samples, so threads run
renders in parallel and the API stays responsive. Jobs are keyed (by render id), which
lets the API tell a running job from one that died with a previous server process.

Vocal separation has a pool of its own with one thread: a job takes minutes, needs the
memory for itself, and must not keep a render waiting.
"""

import contextlib
import logging
import os
import threading
from collections.abc import Callable
from concurrent.futures import CancelledError, Future, ThreadPoolExecutor
from typing import Any, Literal

from app.core.config import settings

logger = logging.getLogger(__name__)

Pool = Literal["audio", "separation"]

_lock = threading.Lock()
_executors: dict[str, ThreadPoolExecutor] = {}
_jobs: dict[str, Future[Any]] = {}


def _get_executor(pool: Pool) -> ThreadPoolExecutor:
    with _lock:
        if pool not in _executors:
            _executors[pool] = ThreadPoolExecutor(
                max_workers=settings.audio_workers if pool == "audio" else 1,
                thread_name_prefix=f"mixsmith-{pool}",
            )
        return _executors[pool]


def submit(key: str, fn: Callable[..., Any], *args: Any, pool: Pool = "audio") -> Future[Any]:
    future = _get_executor(pool).submit(fn, *args)
    with _lock:
        _jobs[key] = future

    def _forget(done: Future[Any]) -> None:
        with _lock:
            if _jobs.get(key) is done:
                del _jobs[key]
        if not done.cancelled() and done.exception() is not None:
            logger.error("Audio job %s failed", key, exc_info=done.exception())

    future.add_done_callback(_forget)
    return future


def cancel(key: str) -> bool:
    """Drop a job that has not started yet. False if it is running, done, or unknown."""
    with _lock:
        future = _jobs.get(key)
    return future is not None and future.cancel()


def is_active(key: str) -> bool:
    """True while a job with this key is queued or running in this process."""
    with _lock:
        future = _jobs.get(key)
    return future is not None and not future.done()


def owner_gone(key: str, pid: int | None) -> bool:
    """True if the process that owns a job can no longer be running it.

    The API and the MCP server are separate processes sharing one database, so a job queued
    by one is not in the other's job table. Only this process's own jobs are judged by the
    job table; another process's job is interrupted once that process has exited.
    """
    if pid is None or pid == os.getpid():
        return not is_active(key)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    return False


def wait(key: str, timeout: float | None = None) -> None:
    """Block until a job finishes (or was never there). Used by tests and scripts."""
    with _lock:
        future = _jobs.get(key)
    if future is not None:
        # A job cancelled while queued is over, too.
        with contextlib.suppress(CancelledError):
            future.exception(timeout=timeout)


def abandon(pool: Pool) -> None:
    """Drop a pool's queued jobs and do not wait for the running one."""
    with _lock:
        executor = _executors.pop(pool, None)
    if executor is not None:
        executor.shutdown(wait=False, cancel_futures=True)


def shutdown() -> None:
    with _lock:
        executors = list(_executors.values())
        _executors.clear()
    for executor in executors:
        executor.shutdown(wait=True, cancel_futures=False)
