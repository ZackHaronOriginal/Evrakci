"""Render job pages as images, and convert millimetre boxes to pixels."""

from __future__ import annotations

from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image

from evrakci.pipeline.pdfium_lock import PDFIUM_LOCK

DPI = 300

# Set in a rendered page's `info` when the page is one scanned image whose resolution tag is
# wrong: how many times larger than the scan's own pixels the page was rendered. OCR reads
# such pages at the scan's size (see TesseractEngine); crops keep the mark.
OVERSAMPLED = "evrakci_oversampled"
_LONGEST_PAGE_MM = 500  # A3 is 420 mm long; a document page longer than this has a wrong tag
_SCAN_COVER = 0.8  # the image covers at least this share of the page
_MIN_OVERSAMPLE = 1.2


def _oversample(page: pdfium.PdfPage, dpi: int) -> float | None:
    """How much `dpi` oversamples the page's scan image, when the page size is impossible.

    Phone and copier scans often store a 300 dpi image tagged 96 dpi; the page then claims to
    be about 656 mm long and renders its text three times too large for OCR."""
    width, height = page.get_size()
    if max(width, height) / 72 * 25.4 <= _LONGEST_PAGE_MM:
        return None
    best = None
    for item in page.get_objects():
        if item.type != pdfium.raw.FPDF_PAGEOBJ_IMAGE:
            continue
        left, bottom, right, top = item.get_bounds()
        if (right - left) * (top - bottom) < _SCAN_COVER * width * height:
            continue
        native = max(item.get_px_size()) / (max(right - left, top - bottom) / 72)
        if native > 0 and (best is None or native > best):
            best = native
    if best is None or dpi / best < _MIN_OVERSAMPLE:
        return None
    return dpi / best


def _render(page: pdfium.PdfPage, dpi: int) -> Image.Image:
    image = page.render(scale=dpi / 72, grayscale=True).to_pil().convert("L")
    factor = _oversample(page, dpi)
    if factor is not None:
        image.info[OVERSAMPLED] = factor
    return image


def render_page(batch_file: Path, index: int, rotation: int = 0, dpi: int = DPI) -> Image.Image:
    """The page as displayed (its own /Rotate applied), turned `rotation` degrees clockwise."""
    with PDFIUM_LOCK:
        pdf = pdfium.PdfDocument(str(batch_file))
        try:
            page = pdf[index]
            try:
                image = _render(page, dpi)
            finally:
                page.close()
        finally:
            pdf.close()
    if rotation % 360:
        image = image.rotate(-(rotation % 360), expand=True, fillcolor=255)
    return image


class PageRenderer:
    """Render several pages of one PDF while opening it only once."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._pdf = None

    def __enter__(self) -> PageRenderer:
        with PDFIUM_LOCK:
            self._pdf = pdfium.PdfDocument(str(self.path))
        return self

    def __exit__(self, *exc) -> None:
        with PDFIUM_LOCK:
            self._pdf.close()

    def render(self, index: int, rotation: int = 0, dpi: int = DPI) -> Image.Image:
        with PDFIUM_LOCK:
            page = self._pdf[index]
            try:
                image = _render(page, dpi)
            finally:
                page.close()
        if rotation % 360:
            image = image.rotate(-(rotation % 360), expand=True, fillcolor=255)
        return image


def mm_box_to_pixels(
    box_mm: tuple[float, float, float, float], size: tuple[int, int], dpi: int = DPI
) -> tuple[int, int, int, int] | None:
    """Pixel box clipped to the image, or None when it lies wholly outside."""
    x0, y0, x1, y1 = (round(v / 25.4 * dpi) for v in box_mm)
    # A box thinner than a pixel still covers at least one pixel.
    x1, y1 = max(x1, x0 + 1), max(y1, y0 + 1)
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(size[0], x1), min(size[1], y1)
    if x0 >= x1 or y0 >= y1:
        return None
    return x0, y0, x1, y1
