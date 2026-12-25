"""Render job pages as images, and convert millimetre boxes to pixels."""

from __future__ import annotations

from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image

from evrakci.pipeline.papersize import paper_scale
from evrakci.pipeline.pdfium_lock import PDFIUM_LOCK

DPI = 300

# Set in a rendered page's `info` when the page is impossibly long, one scanned image, and its
# paper size could not be told (see papersize): how many times larger than the scan's own
# pixels the page was rendered. OCR reads such pages at the scan's size (see TesseractEngine);
# crops keep the mark.
OVERSAMPLED = "evrakci_oversampled"
_LONGEST_PAGE_MM = 500  # A3 is 420 mm long; a document page longer than this has a wrong tag
_SCAN_COVER = 0.8  # the image covers at least this share of the page
_MIN_OVERSAMPLE = 1.2


def _oversample(page: pdfium.PdfPage, dpi: int) -> float | None:
    """How much `dpi` oversamples the page's scan image, when the page size is impossible: its
    text then renders too large for OCR."""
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


def _plain_grey_scan(page: pdfium.PdfPage) -> bool:
    """The page is nothing but pictures of 8-bit grey: no text, drawing, note or transparency.
    PDFium then gives the same pixels in colour as in grey, about three times as fast (for a
    grey result it first converts every pixel of the picture)."""
    if (pdfium.raw.FPDFPage_GetAnnotCount(page) or pdfium.raw.FPDFPage_HasTransparency(page)
            or page.formenv):
        return False
    found = pdfium.raw.FPDF_IMAGEOBJ_METADATA()
    count = pdfium.raw.FPDFPage_CountObjects(page)
    for number in range(count):
        item = pdfium.raw.FPDFPage_GetObject(page, number)
        if (pdfium.raw.FPDFPageObj_GetType(item) != pdfium.raw.FPDF_PAGEOBJ_IMAGE
                or not pdfium.raw.FPDFImageObj_GetImageMetadata(item, page, found)
                or found.colorspace != pdfium.raw.FPDF_COLORSPACE_DEVICEGRAY
                or found.bits_per_pixel != 8):
            return False
    return count > 0


def _grey(page: pdfium.PdfPage, scale: float) -> Image.Image:
    """The page rendered in grey."""
    if _plain_grey_scan(page):
        return Image.fromarray(page.render(scale=scale).to_numpy()[:, :, 0].copy())
    return page.render(scale=scale, grayscale=True).to_pil().convert("L")


def _render(page: pdfium.PdfPage, dpi: int) -> Image.Image:
    """The page at `dpi` of its paper size, so that millimetres on the image are millimetres
    on paper even when the scan's resolution tag is wrong (see papersize)."""
    paper = paper_scale(page)
    image = _grey(page, dpi / 72 * paper)
    factor = _oversample(page, dpi) if paper == 1.0 else None
    if factor is not None:
        image.info[OVERSAMPLED] = factor
    return image


def _turned(image: Image.Image, rotation: int) -> Image.Image:
    if rotation % 360:
        return image.rotate(-(rotation % 360), expand=True, fillcolor=255)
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
    return _turned(image, rotation)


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
        return _turned(image, rotation)

    def paper_scale(self, index: int) -> float:
        """See `papersize.paper_scale`: multiply by its inverse to go from pixels of `render`
        to pixels of the size the file states."""
        with PDFIUM_LOCK:
            page = self._pdf[index]
            try:
                return paper_scale(page)
            finally:
                page.close()


class OpenPages:
    """`render_page` for a read of many pages, from any thread: the PDFs stay open until it is
    closed, as finding a page in a PDF of thousands takes half as long as rendering it. Only
    the last ones used are kept, for a job of thousands of small files; and all are opened
    anew now and then, as PDFium keeps the scan of every page it has rendered (0.75 MB and
    more each) for as long as the PDF is open."""

    KEPT = 8
    ANEW_AFTER = 32  # pages

    def __init__(self) -> None:
        self._open: dict[Path, PageRenderer] = {}  # the last used one at the end
        self._rendered = 0  # pages, since all were opened anew

    def __enter__(self) -> OpenPages:
        return self

    def __exit__(self, *exc) -> None:
        with PDFIUM_LOCK:
            self._close_all()

    def _close_all(self) -> None:
        while self._open:
            self._close_oldest()

    def _close_oldest(self) -> None:
        self._open.pop(next(iter(self._open))).__exit__()

    def render(self, path: Path, index: int, rotation: int = 0, dpi: int = DPI) -> Image.Image:
        with PDFIUM_LOCK:
            if self._rendered >= self.ANEW_AFTER:
                self._close_all()
                self._rendered = 0
            self._rendered += 1
            pages = self._open.pop(path, None)
            if pages is None:
                pages = PageRenderer(path).__enter__()
                if len(self._open) >= self.KEPT:
                    self._close_oldest()
            self._open[path] = pages
            image = pages.render(index, dpi=dpi)
        return _turned(image, rotation)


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
