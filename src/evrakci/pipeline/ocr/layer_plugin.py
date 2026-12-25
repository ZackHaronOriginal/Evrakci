"""OCRmyPDF plugin of the text layer (see textlayer.py): several documents side by side with a
shared limit on their pages, and the Tesseract that stays loaded.

This is only for speed. Pages are read as OCRmyPDF alone reads them, and whatever the loaded
Tesseract cannot do is left to a freshly started one.
"""

from __future__ import annotations

import functools
import os
import threading
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path

from ocrmypdf import _pipeline, hookimpl
from ocrmypdf._pipelines import ocr as pipeline
from ocrmypdf.builtin_plugins import pypdfium as rasterizer
from ocrmypdf.builtin_plugins.concurrency import StandardExecutor
from ocrmypdf.builtin_plugins.tesseract_ocr import TesseractOcrEngine
from ocrmypdf.exceptions import PdfaConversionFailedError
from PIL import Image

from evrakci.pipeline.ocr.loaded import LoadedReaders, reader_beside
from evrakci.pipeline.ocr.tesseract import find_tesseract, no_window
from evrakci.pipeline.pdfium_lock import PDFIUM_LOCK
from evrakci.pipeline.readers import default_workers

AUTO_PAGE = 3  # Tesseract's own page layout mode, used when OCRmyPDF names none
LEAST_DPI = 70  # Tesseract does not believe less, and estimates
HOCR = (b'<?xml version="1.0" encoding="UTF-8"?>\n'
        b'<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en" lang="en">\n'
        b" <head><title></title></head>\n <body>\n%s </body>\n</html>\n")


class _PageLimit:
    """How many pages all running documents may work on at once, together."""

    def __init__(self) -> None:
        self._changed = threading.Condition()
        self._running = self._most = 0

    @contextmanager
    def one(self):
        with self._changed:
            if not self._running:
                self._most = default_workers()  # as much memory as is free now
            self._changed.wait_for(lambda: self._running < self._most)
            self._running += 1
        try:
            yield
        finally:
            with self._changed:
                self._running -= 1
                self._changed.notify()


_LIMIT = _PageLimit()
_LOADED = LoadedReaders()


class _SharedExecutor(StandardExecutor):
    def _execute(self, *, use_threads, task, **options) -> None:
        def limited(*args):
            with _LIMIT.one():
                return task(*args)

        # Worker processes cannot share a limit.
        super()._execute(use_threads=use_threads, task=limited if use_threads else task,
                         **options)


class _LoadedEngine(TesseractOcrEngine):
    @staticmethod
    def generate_hocr(input_file: Path, output_hocr: Path, output_text: Path, options) -> None:
        page = _read_loaded(input_file, options)
        if page is None:
            TesseractOcrEngine.generate_hocr(input_file, output_hocr, output_text, options)
            return
        output_hocr.write_bytes(HOCR % page)
        output_text.write_bytes(b"")  # the plain text is for a side file nobody asked for


def _read_loaded(picture: Path, options) -> bytes | None:
    """The page part of the picture's hOCR file; None when Tesseract has to be started."""
    settings = options.tesseract
    program = find_tesseract()
    reader = reader_beside(program) if program is not None else None
    if (reader is None or options.sidecar or settings.config or settings.oem is not None
            or settings.user_words or settings.user_patterns or settings.thresholding):
        return None
    command = [str(reader), "+".join(options.languages)]
    if "TESSDATA_PREFIX" in os.environ:
        command.append(os.environ["TESSDATA_PREFIX"])
    with Image.open(picture) as image:
        across, down = (round(value) for value in image.info.get("dpi", (0, 0)))
        if across != down or down < LEAST_DPI:
            return None
        psm = AUTO_PAGE if settings.pagesegmode is None else settings.pagesegmode
        return _LOADED.read(command, image, psm, settings.timeout, no_window(), "hocr", down)


def _save_unpacked(image: Image.Image, output_file: Path, format_name: str) -> None:
    """The page picture Tesseract reads, thrown away after that: the same pixels as OCRmyPDF's
    own saving, which spends 1.3 s a page on packing it as small as it can. (Its name still
    ends in .png; Pillow and Tesseract go by what is in a file.)"""
    if format_name == "PNG" and image.mode in ("L", "RGB"):
        format_name = "TIFF"
    image.save(output_file, format=format_name, dpi=image.info["dpi"])


def _one_at_a_time(work: Callable) -> Callable:
    @functools.wraps(work)
    def alone(*args, **options):
        with _FINISHING:
            return work(*args, **options)
    return alone


def _twice(check: Callable) -> Callable:
    """A refusal counts when a second look says the same."""
    @functools.wraps(check)
    def look(*args, **options):
        try:
            return check(*args, **options)
        except PdfaConversionFailedError:
            return check(*args, **options)
    return look


def _replace(module, name: str, change: Callable) -> None:
    if hasattr(module, name):  # a test notices when a new OCRmyPDF renames it
        setattr(module, name, change(getattr(module, name)))


# OCRmyPDF has no hooks for these. Its PDF/A check takes any Python warning given anywhere in
# the program at that moment for a fault of the file: documents are finished one at a time, and
# a refused one is looked at again (a page being read next to it may have warned).
_FINISHING = threading.RLock()
_replace(pipeline, "postprocess", _one_at_a_time)
_replace(pipeline, "report_output_pdf", _one_at_a_time)
_replace(_pipeline, "try_speculative_pdfa", _twice)
_replace(_pipeline, "_final_speculative_pdfa_passes", _twice)
_replace(rasterizer, "_save_image", lambda _: _save_unpacked)
# It draws pages with the PDFium this program also uses, which stands one call at a time.
rasterizer._pdfium_lock = PDFIUM_LOCK


@hookimpl
def get_executor(progressbar_class):
    return _SharedExecutor(pbar_class=progressbar_class)


@hookimpl
def get_ocr_engine(options):
    return _LoadedEngine()
