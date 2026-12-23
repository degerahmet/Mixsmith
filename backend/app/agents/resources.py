"""Resource manager: memory pressure, and slots for local inference and heavy DSP.

On an 8 GB Mac the studio, the browser, Ollama with a 4B model (about 3 GB), and an
audio render compete for the same unified memory. The manager keeps that safe:

- **Slots.** ``slot("inference")`` and ``slot("dsp")`` are counting semaphores sized by
  the hardware profile (one each on ``low_memory``). With ``exclusive_heavy_stages`` a
  single extra lock also keeps inference and DSP from overlapping.
- **Memory pressure.** Before a slot is granted, the manager reads the system's memory
  state. While pressure is critical (and stays critical for a few samples) heavy work
  waits instead of starting, until pressure eases, the deadline passes, or the execution
  is cancelled.

Memory is read with the standard library: on macOS from the kernel's memory-pressure
level (``kern.memorystatus_vm_pressure_level``), ``vm_stat`` and ``vm.swapusage``, which
reflect unified memory and swapping better than free RAM; on Linux from
``/proc/meminfo`` and PSI (``/proc/pressure/memory``); on Windows from
``GlobalMemoryStatusEx``. ``psutil`` is used when installed.
"""

import contextlib
import logging
import os
import platform
import re
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from app.agents.base import CancelToken

logger = logging.getLogger(__name__)

SlotKind = Literal["inference", "dsp"]
Pressure = Literal["normal", "warning", "critical", "unknown"]

PROBE_CACHE_SECONDS = 2.0
# Critical readings in a row before heavy work is deferred ("sustained" pressure).
SUSTAINED_SAMPLES = 3
WAIT_POLL_SECONDS = 0.25


class ResourceUnavailableError(Exception):
    def __init__(self, code: Literal["resource_timeout", "cancelled"], message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class MemoryStatus:
    total_mb: float | None
    available_mb: float | None
    swap_used_mb: float | None
    pressure: Pressure
    source: str
    process_rss_mb: float | None
    process_peak_rss_mb: float | None

    def to_dict(self) -> dict[str, Any]:
        return {k: (round(v, 1) if isinstance(v, float) else v) for k, v in asdict(self).items()}


def _run(args: list[str]) -> str | None:
    # Fixed argument lists only: nothing user-controlled reaches these commands.
    try:
        out = subprocess.run(args, capture_output=True, text=True, timeout=2, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout if out.returncode == 0 else None


def _peak_rss_mb() -> float | None:
    if sys.platform == "win32":
        return None
    import resource  # Does not exist on Windows.

    try:
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    except (AttributeError, ValueError, OSError):
        return None
    # Bytes on macOS, kilobytes on Linux.
    return peak / (1024 * 1024) if sys.platform == "darwin" else peak / 1024


def _process_rss_mb() -> float | None:
    try:
        import psutil  # type: ignore[import-untyped]

        return float(psutil.Process().memory_info().rss) / (1024 * 1024)
    except Exception:
        pass
    statm = "/proc/self/statm"
    if os.path.exists(statm):
        try:
            with open(statm) as handle:
                pages = int(handle.read().split()[1])
            return pages * os.sysconf("SC_PAGE_SIZE") / (1024 * 1024)
        except (OSError, ValueError, IndexError):
            return None
    out = _run(["ps", "-o", "rss=", "-p", str(os.getpid())])
    try:
        return int(out.strip()) / 1024 if out else None
    except ValueError:
        return None


def _macos() -> tuple[float | None, float | None, float | None, Pressure]:
    total = available = swap = None
    pressure: Pressure = "unknown"
    out = _run(["sysctl", "-n", "hw.memsize"])
    if out and out.strip().isdigit():
        total = int(out.strip()) / (1024 * 1024)
    level = _run(["sysctl", "-n", "kern.memorystatus_vm_pressure_level"])
    if level and level.strip().isdigit():
        levels: dict[int, Pressure] = {1: "normal", 2: "warning", 4: "critical"}
        pressure = levels.get(int(level.strip()), "unknown")
    vm = _run(["vm_stat"])
    if vm:
        page = re.search(r"page size of (\d+) bytes", vm)
        size = int(page.group(1)) if page else 16384
        counts = {
            m.group(1): int(m.group(2)) for m in re.finditer(r'"?Pages ([\w ]+?)"?:\s+(\d+)\.', vm)
        }
        free = sum(counts.get(k, 0) for k in ("free", "inactive", "speculative", "purgeable"))
        available = free * size / (1024 * 1024)
    swapusage = _run(["sysctl", "-n", "vm.swapusage"])
    if swapusage:
        used = re.search(r"used = ([\d.]+)M", swapusage)
        swap = float(used.group(1)) if used else None
    return total, available, swap, pressure


def _linux() -> tuple[float | None, float | None, float | None, Pressure]:
    info: dict[str, int] = {}
    try:
        with open("/proc/meminfo") as handle:
            for line in handle:
                key, _, rest = line.partition(":")
                info[key] = int(rest.split()[0])
    except (OSError, ValueError, IndexError):
        return None, None, None, "unknown"
    total = info.get("MemTotal", 0) / 1024 or None
    available = info.get("MemAvailable", 0) / 1024 or None
    swap = (info.get("SwapTotal", 0) - info.get("SwapFree", 0)) / 1024
    pressure: Pressure = "unknown"
    try:
        with open("/proc/pressure/memory") as handle:
            some = re.search(r"some avg10=([\d.]+)", handle.read())
        if some:
            avg = float(some.group(1))
            pressure = "critical" if avg >= 30 else "warning" if avg >= 10 else "normal"
    except OSError:
        pass
    return total, available, swap, pressure


def _windows() -> tuple[float | None, float | None, float | None, Pressure]:
    """Physical memory only. Windows has no pressure level, so it follows from what is free."""
    if sys.platform != "win32":
        return None, None, None, "unknown"
    import ctypes

    class Status(ctypes.Structure):  # MEMORYSTATUSEX
        _fields_ = (
            ("size", ctypes.c_ulong),
            ("load_percent", ctypes.c_ulong),
            *((f"value_{index}", ctypes.c_ulonglong) for index in range(7)),
        )

    status = Status(size=ctypes.sizeof(Status))
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None, None, None, "unknown"
    return status.value_0 / 2**20, status.value_1 / 2**20, None, "unknown"


def system_memory() -> MemoryStatus:
    """Read the machine's memory state. Never raises."""
    system = platform.system()
    if system == "Darwin":
        total, available, swap, pressure = _macos()
        source = "macos"
    elif system == "Linux":
        total, available, swap, pressure = _linux()
        source = "linux"
    elif system == "Windows":
        total, available, swap, pressure = _windows()
        source = "windows"
    else:
        total = available = swap = None
        pressure = "unknown"
        source = system.lower() or "unknown"
    if total is None or available is None:
        try:
            import psutil

            vm = psutil.virtual_memory()
            total, available = vm.total / 2**20, vm.available / 2**20
            swap = psutil.swap_memory().used / 2**20
            source += "+psutil"
        except Exception:
            pass
    if pressure == "unknown" and total and available is not None:
        free = available / total
        pressure = "critical" if free < 0.05 else "warning" if free < 0.12 else "normal"
    return MemoryStatus(
        total_mb=total,
        available_mb=available,
        swap_used_mb=swap,
        pressure=pressure,
        source=source,
        process_rss_mb=_process_rss_mb(),
        process_peak_rss_mb=_peak_rss_mb(),
    )


@dataclass
class _Slots:
    inference: threading.BoundedSemaphore
    dsp: threading.BoundedSemaphore
    heavy: "threading.Lock | None"


@dataclass
class ResourceLimits:
    max_local_inference_jobs: int = 1
    max_audio_processing_jobs: int = 1
    exclusive_heavy_stages: bool = True
    memory_reserve_mb: int = 1536


@dataclass
class _Counters:
    active: dict[str, int] = field(default_factory=lambda: {"inference": 0, "dsp": 0})
    waiting: dict[str, int] = field(default_factory=lambda: {"inference": 0, "dsp": 0})
    deferred_for_pressure: int = 0
    granted: int = 0


class ResourceManager:
    def __init__(
        self,
        limits: ResourceLimits | None = None,
        probe: Callable[[], MemoryStatus] = system_memory,
    ) -> None:
        self._probe = probe
        self._lock = threading.Lock()
        self._limits = limits or ResourceLimits()
        self._slots = self._make_slots(self._limits)
        self._counters = _Counters()
        self._last: tuple[float, MemoryStatus] | None = None
        self._history: deque[Pressure] = deque(maxlen=SUSTAINED_SAMPLES)

    @staticmethod
    def _make_slots(limits: ResourceLimits) -> _Slots:
        return _Slots(
            inference=threading.BoundedSemaphore(limits.max_local_inference_jobs),
            dsp=threading.BoundedSemaphore(limits.max_audio_processing_jobs),
            heavy=threading.Lock() if limits.exclusive_heavy_stages else None,
        )

    @property
    def limits(self) -> ResourceLimits:
        return self._limits

    def configure(self, limits: ResourceLimits) -> bool:
        """Apply new limits. Slots are rebuilt only while nothing holds or waits for one;
        returns False (and keeps the old slots) otherwise."""
        with self._lock:
            if limits == self._limits:
                return True
            busy = any(self._counters.active.values()) or any(self._counters.waiting.values())
            if busy:
                return False
            self._limits = limits
            self._slots = self._make_slots(limits)
            return True

    def memory(self, *, fresh: bool = False) -> MemoryStatus:
        now = time.monotonic()
        with self._lock:
            last = self._last
        if last and not fresh and now - last[0] < PROBE_CACHE_SECONDS:
            return last[1]
        status = self._probe()
        with self._lock:
            self._last = (now, status)
            self._history.append(status.pressure)
        return status

    def sustained_pressure(self) -> bool:
        """True when memory pressure has been critical for the last few readings, or the
        free memory is below the profile's reserve."""
        status = self.memory()
        with self._lock:
            history = list(self._history)
        if (
            status.available_mb is not None
            and status.available_mb < self._limits.memory_reserve_mb / 4
        ):
            return True
        return len(history) == SUSTAINED_SAMPLES and all(p == "critical" for p in history)

    @contextlib.contextmanager
    def slot(
        self,
        kind: SlotKind,
        cancel: CancelToken,
        deadline: float,
        on_wait: Callable[[str], None] | None = None,
    ) -> Iterator[None]:
        """Hold a slot of ``kind`` for the duration of the block.

        Waits while memory pressure is sustained or every slot is taken. Raises
        ``ResourceUnavailableError`` when cancelled or when ``deadline``
        (``time.monotonic()``) passes first. Releasing always happens, even on errors.
        """
        acquired: list[Any] = []
        with self._lock:
            # Read the slots under the lock that ``configure`` checks, so they cannot be
            # replaced between here and the release.
            self._counters.waiting[kind] += 1
            slots = self._slots
        semaphore = slots.inference if kind == "inference" else slots.dsp
        told = False
        try:
            while True:
                self._check(cancel, deadline, kind)
                if self.sustained_pressure():
                    if not told and on_wait:
                        on_wait(f"Waiting: memory pressure is high, so {kind} work is deferred")
                        told = True
                    with self._lock:
                        self._counters.deferred_for_pressure += 1
                    cancel.wait(WAIT_POLL_SECONDS * 4)
                    continue
                if semaphore.acquire(timeout=WAIT_POLL_SECONDS):
                    acquired.append(semaphore)
                    break
                if not told and on_wait:
                    on_wait(f"Waiting for a free {kind} slot")
                    told = True
            if slots.heavy is not None:
                while not slots.heavy.acquire(timeout=WAIT_POLL_SECONDS):
                    self._check(cancel, deadline, kind)
                    if not told and on_wait:
                        on_wait("Waiting: inference and audio processing run one at a time")
                        told = True
                acquired.append(slots.heavy)
            with self._lock:
                self._counters.waiting[kind] -= 1
                self._counters.active[kind] += 1
                self._counters.granted += 1
        except BaseException:
            for lock in reversed(acquired):
                lock.release()
            with self._lock:
                self._counters.waiting[kind] -= 1
            raise
        try:
            yield
        finally:
            for lock in reversed(acquired):
                lock.release()
            with self._lock:
                self._counters.active[kind] -= 1

    @staticmethod
    def _check(cancel: CancelToken, deadline: float, kind: str) -> None:
        if cancel.cancelled:
            raise ResourceUnavailableError("cancelled", "Cancelled while waiting for resources")
        if time.monotonic() >= deadline:
            raise ResourceUnavailableError(
                "resource_timeout", f"No {kind} capacity became free before the time limit"
            )

    def status(self) -> dict[str, Any]:
        memory = self.memory()
        with self._lock:
            return {
                "memory": memory.to_dict(),
                "sustained_pressure": len(self._history) == SUSTAINED_SAMPLES
                and all(p == "critical" for p in self._history),
                "limits": asdict(self._limits),
                "active": dict(self._counters.active),
                "waiting": dict(self._counters.waiting),
                "deferred_for_pressure": self._counters.deferred_for_pressure,
                "granted": self._counters.granted,
            }
