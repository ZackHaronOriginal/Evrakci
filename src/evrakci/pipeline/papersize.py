"""The true paper size of a page whose file states a wrong one.

Copiers and phone apps often store a 300 dpi scan tagged 96 dpi: an A4 page then claims to be
about 656 x 928 mm, so every millimetre distance of a template would be three times too short
on it. The page is one picture, so its pixels tell the paper size.
"""

from __future__ import annotations

import math

import pypdfium2 as pdfium

_PT_MM = 25.4 / 72
LONGEST_PLAIN_MM = 310  # A4 is 297 mm long: a shorter page is believed as it is
_A3_MM = (297, 420)
_LOWEST_SCAN_DPI = 150  # scanners do not scan documents below this; a lower tag is a default
_SCAN_COVER = 0.8  # the picture covers at least this share of the page
_USUAL_DPI = (300, 200, 400, 600, 240, 150)  # the first one that gives an A4 page wins
_LONGEST_SCAN_MM = 450  # a little over A3


def _near(sides: tuple[float, float], paper: tuple[float, float], share: float) -> bool:
    return all(math.isclose(a, b, rel_tol=share)
               for a, b in zip(sorted(sides), paper, strict=True))


def paper_scale(page: pdfium.PdfPage) -> float:
    """The factor from the size the page claims to its paper size: 1.0 when the claim is
    believable, below 1.0 for a scan tagged with too low a resolution. The caller holds
    PDFIUM_LOCK."""
    width, height = page.get_size()
    claimed = (width * _PT_MM, height * _PT_MM)
    if max(claimed) <= LONGEST_PLAIN_MM or _near(claimed, _A3_MM, 0.03):
        return 1.0
    best = None  # (pixels, points) of the picture's long side
    for item in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE]):
        left, bottom, right, top = item.get_bounds()
        if (right - left) * (top - bottom) < _SCAN_COVER * width * height:
            continue
        pixels, points = max(item.get_px_size()), max(right - left, top - bottom)
        if points > 0 and (best is None or pixels / points > best):
            best = pixels / points
    if best is None or not 0 < best * 72 < _LOWEST_SCAN_DPI:
        return 1.0
    tagged = best * 72

    def paper(dpi: int) -> tuple[float, float]:
        return claimed[0] * tagged / dpi, claimed[1] * tagged / dpi

    for dpi in _USUAL_DPI:
        if _near(paper(dpi), (210, 297), 0.02):
            return tagged / dpi
    # a cropped or odd page: 300 dpi, unless that would still be impossibly large
    return tagged / (300 if max(paper(300)) <= _LONGEST_SCAN_MM else 600)


def paper_size(page: pdfium.PdfPage) -> tuple[float, float]:
    """(width, height) in points, as displayed, at the page's true paper size."""
    scale = paper_scale(page)
    width, height = page.get_size()
    return width * scale, height * scale
