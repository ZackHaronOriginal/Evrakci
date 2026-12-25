"""Tesseract kept loaded: `evrakci-reader` (packaging/reader), which ships beside tesseract.exe.

Starting Tesseract and loading its language data takes about as long as reading a value, so one
of these programs stays open for each page that is read at once and reads page after page. It
gives what `tesseract` gives. Whatever goes wrong with it, the caller starts Tesseract
itself, as it does where the program is missing.
"""

from __future__ import annotations

import os
import subprocess
import threading
import time
import weakref
from collections.abc import Sequence
from pathlib import Path

from PIL import Image

__all__ = ["LoadedReaders", "reader_beside"]

IDLE_SECONDS = 20  # a reader nobody used this long is closed: it holds up to 90 MB
CHANNELS = {"L": 1, "RGB": 3}


def reader_beside(tesseract: Path) -> Path | None:
    """The reader that belongs to this Tesseract program, if it came with one."""
    path = tesseract.with_name("evrakci-reader" + tesseract.suffix)
    return path if path.is_file() else None


class _Reader:
    """One running program."""

    def __init__(self, command: Sequence[str], options: dict) -> None:
        self.used = time.monotonic()
        self._process = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env={**os.environ, "OMP_THREAD_LIMIT": "1"}, **options)

    def read(self, image: Image.Image, psm: int, timeout: float, form: str,
             dpi: int) -> bytes | None:
        """The image's words as `form`; None when the program could not read it."""
        limit = threading.Timer(timeout, self._process.kill)
        limit.daemon = True
        limit.start()
        try:
            head = f"{form} {psm} {dpi} {image.width} {image.height} {CHANNELS[image.mode]}\n"
            self._process.stdin.write(head.encode("ascii"))
            self._process.stdin.write(image.tobytes())
            self._process.stdin.flush()
            status, _, size = self._process.stdout.readline().partition(b" ")
            if status != b"ok":
                return None
            answer = self._process.stdout.read(int(size))
            return answer if len(answer) == int(size) else None
        except (OSError, ValueError):  # it ended: the pipe is broken
            return None
        finally:
            limit.cancel()
            self.used = time.monotonic()

    def close(self) -> None:
        self._process.kill()
        for pipe in (self._process.stdin, self._process.stdout):
            try:
                pipe.close()
            except OSError:  # what was still to be written to it
                pass
        self._process.wait()


def _close_all(readers: list[_Reader]) -> None:
    while readers:
        readers.pop().close()


class LoadedReaders:
    """The open programs of one engine: as many as pages were read at once."""

    def __init__(self) -> None:
        self._free: list[_Reader] = []  # not reading now, the last used one at the end
        self._command: tuple[str, ...] = ()  # what the free ones were started with
        self._lock = threading.Lock()
        self._watched = False
        weakref.finalize(self, _close_all, self._free)  # also when the program ends

    def read(self, command: Sequence[str], image: Image.Image, psm: int, timeout: float,
             options: dict, form: str = "tsv", dpi: int = 300) -> bytes | None:
        """The image's words as a table ("tsv") or as the page part of an hOCR file ("hocr"),
        or None: then Tesseract itself has to read it."""
        if image.mode not in CHANNELS:
            return None
        command = tuple(command)
        with self._lock:
            if command != self._command:  # another Tesseract or other data was chosen
                _close_all(self._free)
                self._command = command
            reader = self._free.pop() if self._free else None
        if reader is None:
            try:
                reader = _Reader(command, options)
            except OSError:
                return None
        answer = reader.read(image, psm, timeout, form, dpi)
        with self._lock:
            keep = answer is not None and command == self._command
            if keep:
                self._free.append(reader)
                self._watch()
        if not keep:
            reader.close()
        return answer

    def _watch(self) -> None:
        """Look again later for readers nobody uses (called with the lock held)."""
        if self._watched:
            return
        self._watched = True
        timer = threading.Timer(IDLE_SECONDS, _close_idle, [weakref.ref(self)])
        timer.daemon = True
        timer.start()

    def close_idle(self) -> None:
        with self._lock:
            self._watched = False
            now = time.monotonic()
            while self._free and now - self._free[0].used >= IDLE_SECONDS:
                self._free.pop(0).close()
            if self._free:
                self._watch()


def _close_idle(readers: weakref.ref[LoadedReaders]) -> None:
    alive = readers()
    if alive is not None:
        alive.close_idle()
