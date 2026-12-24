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
from collections import deque
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import CancelledError, ThreadPoolExecutor
from typing import TypeVar

__all__ = ["default_workers", "free_memory_mb", "in_order", "processors"]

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


def in_order(items: Iterable[Item], read: Callable[[Item], Result], workers: int,
             should_stop: Callable[[], bool] | None = None) -> Iterator[Result]:
    """`read(item)` of every item, `workers` at once, given back in the order of the items.

    After `should_stop` says so no new item is begun; the results of those already begun still
    come. An error of `read` is raised in its turn. When the caller stops asking (or an error
    goes up), what is running is waited for and dropped."""
    def stopped() -> bool:
        return should_stop is not None and should_stop()

    if workers <= 1:
        for item in items:
            if stopped():
                return
            yield read(item)
        return
    waiting = iter(items)
    pending: deque = deque()
    pool = ThreadPoolExecutor(workers)
    try:
        while True:
            if stopped():
                for future in pending:
                    future.cancel()  # does nothing to one that has begun
                waiting = iter(())
            # twice as many as run, so a slow first page does not leave the others idle
            while len(pending) < 2 * workers:
                try:
                    pending.append(pool.submit(read, next(waiting)))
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
