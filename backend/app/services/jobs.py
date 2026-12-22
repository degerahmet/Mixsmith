"""Background work for CPU-heavy audio jobs, kept off the FastAPI event loop.

A small thread pool inside the backend process: no broker, no extra service. Pedalboard,
NumPy, SciPy, and libsndfile release the GIL while they crunch samples, so threads run
renders in parallel and the API stays responsive. Jobs are keyed (by render id), which
lets the API tell a running job from one that died with a previous server process.
"""

import contextlib
import logging
import threading
from collections.abc import Callable
from concurrent.futures import CancelledError, Future, ThreadPoolExecutor
from typing import Any

from app.core.config import settings

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_executor: ThreadPoolExecutor | None = None
_jobs: dict[str, Future[Any]] = {}


def _get_executor() -> ThreadPoolExecutor:
    global _executor
    with _lock:
        if _executor is None:
            _executor = ThreadPoolExecutor(
                max_workers=settings.audio_workers, thread_name_prefix="mixsmith-audio"
            )
        return _executor


def submit(key: str, fn: Callable[..., Any], *args: Any) -> Future[Any]:
    future = _get_executor().submit(fn, *args)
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


def wait(key: str, timeout: float | None = None) -> None:
    """Block until a job finishes (or was never there). Used by tests and scripts."""
    with _lock:
        future = _jobs.get(key)
    if future is not None:
        # A job cancelled while queued is over, too.
        with contextlib.suppress(CancelledError):
            future.exception(timeout=timeout)


def shutdown() -> None:
    global _executor
    with _lock:
        executor, _executor = _executor, None
    if executor is not None:
        executor.shutdown(wait=True, cancel_futures=False)
