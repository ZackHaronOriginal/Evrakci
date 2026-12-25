"""Reading side by side: how many readers this computer can take, and running them in order.

Each reader is one thread that waits for its own Tesseract process, so the number of readers is
the number of processor threads the reading uses. It is taken from the computer when a read
starts: its processors less a little for the window and other programs, and no more than the
free memory holds.
"""

from __future__ import annotations

import ctypes
import os
import sys
import threading
from collections import deque
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import CancelledError, ThreadPoolExecutor
from contextlib import contextmanager
from typing import TypeVar

__all__ = ["Places", "ask_for_full_speed", "default_workers", "free_memory_mb", "in_order",
           "processors"]

READER_MB = 250  # one Tesseract process (90 MB on a dense page), its page images, and room
SPARE_MB = 1024  # left for the window, the system and other programs
SMALL_PC = 4  # up to this many processors one is left free, above it two

Item = TypeVar("Item")
Result = TypeVar("Result")


def processors() -> int:
    """The processor threads this program may use (a container or taskset can allow fewer)."""
    if hasattr(os, "sched_getaffinity"):
        return len(os.sched_getaffinity(0)) or 1
    return os.cpu_count() or 1


class _MemoryStatus(ctypes.Structure):
    """MEMORYSTATUSEX of the Windows API."""

    _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong),
                *((name, ctypes.c_ulonglong) for name in (
                    "total", "available", "total_page", "available_page", "total_virtual",
                    "available_virtual", "available_extended"))]


class _PowerThrottling(ctypes.Structure):
    """PROCESS_POWER_THROTTLING_STATE of the Windows API."""

    _fields_ = [("version", ctypes.c_ulong), ("control", ctypes.c_ulong),
                ("state", ctypes.c_ulong)]


def ask_for_full_speed() -> None:
    """Windows 11 may keep the work of a hidden or minimised window on the slow cores at a low
    speed; a pile that is being read is waited for. Best effort, and nothing elsewhere. (The
    Tesseract that stays loaded asks for itself, see packaging/reader.)"""
    if sys.platform != "win32":
        return
    try:
        kernel = ctypes.WinDLL("kernel32")
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.SetProcessInformation.argtypes = [
            ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong]
        state = _PowerThrottling(version=1, control=1, state=0)  # execution speed: not held back
        kernel.SetProcessInformation(kernel.GetCurrentProcess(), 4, ctypes.byref(state),
                                     ctypes.sizeof(state))
    except (OSError, AttributeError):
        pass


def free_memory_mb() -> int | None:
    """Memory programs can take now without swapping, or None when the system does not say."""
    try:
        if sys.platform == "win32":
            status = _MemoryStatus(length=ctypes.sizeof(_MemoryStatus))
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return None
            return status.available // 2**20
        with open("/proc/meminfo", encoding="ascii") as lines:
            for line in lines:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) // 1024
    except (OSError, ValueError, AttributeError):
        pass
    return None


def default_workers() -> int:
    """How many pages to read at once on this computer, as it is now."""
    count = processors()
    workers = max(1, count - (1 if count <= SMALL_PC else 2))
    free = free_memory_mb()
    if free is not None:
        workers = min(workers, max(1, (free - SPARE_MB) // READER_MB))
    return workers


class Places:
    """How many pages several documents may be worked on at once, together. Each document
    takes a place per page, at most all: small ones fill the computer together, a big one has
    it alone."""

    def __init__(self, count: int) -> None:
        self._count = self._free = count
        self._changed = threading.Condition()

    @contextmanager
    def take(self, wanted: int, should_stop: Callable[[], bool]) -> Iterator[int]:
        """The places given, once they are free; CancelledError when `should_stop` says so."""
        places = max(1, min(wanted, self._count))
        with self._changed:
            self._changed.wait_for(lambda: should_stop() or self._free >= places)
            if should_stop():
                raise CancelledError
            self._free -= places
        try:
            yield places
        finally:
            with self._changed:
                self._free += places
                self._changed.notify_all()


def in_order(items: Iterable[Item], read: Callable[[Item], Result], workers: int,
             should_stop: Callable[[], bool] | None = None) -> Iterator[Result]:
    """`read(item)` of every item, `workers` at once, given back in the order of the items.

    After `should_stop` says so no new item is begun; the results of those already begun still
    come, without a gap: an item before one that has begun is read too. An error of `read` is
    raised in its turn. When the caller stops asking (or an error goes up), what is running is
    waited for and dropped. Readers ask `should_stop` too, so it must be safe in any thread."""
    def stopped() -> bool:
        return should_stop is not None and should_stop()

    if workers <= 1:
        for item in items:
            if stopped():
                return
            yield read(item)
        return
    ask_for_full_speed()
    gate = threading.Lock()
    begun = 0  # every item before this number has begun, or will
    ended = False

    def read_unless_stopped(number: int, item: Item) -> Result:
        nonlocal begun, ended
        with gate:
            if number >= begun:
                ended = ended or stopped()
                if ended:
                    raise CancelledError
                begun = number + 1
        return read(item)

    waiting = enumerate(items)
    pending: deque = deque()
    pool = ThreadPoolExecutor(workers)
    try:
        while True:
            # twice as many as run, so a slow first page does not leave the others idle
            while len(pending) < 2 * workers and not stopped():
                try:
                    pending.append(pool.submit(read_unless_stopped, *next(waiting)))
                except StopIteration:
                    break
            if not pending:
                return
            try:
                result = pending.popleft().result()
            except CancelledError:
                return
            yield result
    finally:
        pool.shutdown(cancel_futures=True)
