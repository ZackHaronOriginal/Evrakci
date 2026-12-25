"""The usual clean-up before OCR: straighten and turn black-and-white.

Applied the same way to every engine when a comparison asks for it.
"""

from __future__ import annotations

import numpy as np
from PIL import Image, ImageOps

# Search range and step for skew, in degrees.
_MAX_SKEW = 5.0
_STEP = 0.1
_WORK_WIDTH = 800  # estimate on a smaller copy, for speed
# Below this angle a crop is left as it is.
_MIN_CORRECTION = 0.2

# Field crops are read best with a white margin and lines about this tall (ink rows,
# capitals plus descenders); Tesseract reads text under ~10 px x-height poorly.
# Measured in docs/superpowers/specs/2026-12-18-ocr-accuracy-design.md.
OCR_LINE_PX = 32
OCR_MAX_SCALE = 4.0
OCR_BORDER = 20
GREY_PAPER = 245  # a box whose brightest tenth is darker than this lies on a grey background
_ROW_INK_SHARE = 0.01  # a row with ink in at least this share of the width is text
_MIN_LINE_PX = 3  # shorter ink runs are rules and specks
_PIECE_SHARE = 3  # a run under a third of the tallest is a piece of a line


def as_gray(image: Image.Image) -> Image.Image:
    """The image in grey; one that is grey already is not copied (do not change it)."""
    return image if image.mode == "L" else image.convert("L")


def binarize(image: Image.Image) -> Image.Image:
    """Black and white with Otsu's threshold."""
    gray = as_gray(image)
    histogram = gray.histogram()
    total = sum(histogram)
    weighted_total = sum(i * count for i, count in enumerate(histogram))
    best_threshold, best_variance = 128, -1.0
    background = weighted_background = 0.0
    for threshold, count in enumerate(histogram):
        background += count
        if background == 0:
            continue
        foreground = total - background
        if foreground == 0:
            break
        weighted_background += threshold * count
        mean_background = weighted_background / background
        mean_foreground = (weighted_total - weighted_background) / foreground
        variance = background * foreground * (mean_background - mean_foreground) ** 2
        if variance > best_variance:
            best_variance, best_threshold = variance, threshold
    return gray.point(lambda v: 255 if v > best_threshold else 0)


def _row_score(image: Image.Image) -> float:
    """How sharply ink is concentrated in rows: high when text lines are horizontal."""
    width, height = image.size
    data = image.tobytes()
    rows = [width - sum(data[y * width : (y + 1) * width]) / 255 for y in range(height)]
    return sum((rows[i + 1] - rows[i]) ** 2 for i in range(len(rows) - 1))


def estimate_skew(image: Image.Image) -> float:
    """The angle (degrees, counter-clockwise) the content is rotated by."""
    small = binarize(image)
    if small.width > _WORK_WIDTH:
        small = small.resize(
            (_WORK_WIDTH, max(1, round(small.height * _WORK_WIDTH / small.width)))
        ).point(lambda v: 255 if v > 128 else 0)
    best_angle, best_score = 0.0, -1.0
    steps = round(_MAX_SKEW / _STEP)
    for step in range(-steps, steps + 1):
        angle = step * _STEP
        straightened = small.rotate(-angle, fillcolor=255)
        score = _row_score(straightened)
        if score > best_score:
            best_score, best_angle = score, angle
    return best_angle


def line_height(image: Image.Image) -> int | None:
    """The middle height of the text lines in a crop, in pixels, or None without text."""
    ink = binarize(image)
    rows = np.count_nonzero(np.asarray(ink) == 0, axis=1).tolist()  # ink pixels of each row
    columns = ink.point(lambda v: 255 - v).getbbox()  # the text, not the empty rest of the crop
    if columns is None:
        return None
    least = max(2, _ROW_INK_SHARE * (columns[2] - columns[0]))
    runs, run = [], 0
    for count in rows:
        if count >= least:
            run += 1
        elif run:
            runs.append(run)
            run = 0
    runs.append(run)
    runs = [r for r in runs if r >= _MIN_LINE_PX]
    if not runs:
        return None
    # Accents and cedillas can split off a few rows; they are much shorter than a line.
    runs = sorted(r for r in runs if r * _PIECE_SHARE >= max(runs))
    return runs[len(runs) // 2]


def fit_for_ocr(image: Image.Image) -> Image.Image:
    """Scale small lines up to OCR_LINE_PX (bicubic, capped), make a grey background white
    and add a white border."""
    image = as_gray(image)
    tall = line_height(image)
    if tall is not None and tall < OCR_LINE_PX:
        scale = min(OCR_MAX_SCALE, OCR_LINE_PX / tall)
        size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
        image = image.resize(size, Image.Resampling.BICUBIC)
    return ImageOps.expand(whiten(image), border=OCR_BORDER, fill=255)


def whiten(image: Image.Image) -> Image.Image:
    """A box on a grey background (a printed screen, a shaded form) in black and white.
    The cut lies halfway between its ink (the darkest 5 %) and its background (the brightest
    tenth): with no white paper in the box, Tesseract's own threshold reads nothing. A box on
    white paper (brightest tenth at GREY_PAPER or above) is returned unchanged. Otsu's
    threshold lost words on dithered screens, so it is not used here."""
    histogram = image.histogram()
    total = sum(histogram)
    background = _level(histogram, total * 0.9) if total else 255
    if background >= GREY_PAPER:
        return image
    cut = (_level(histogram, total * 0.05) + background) // 2
    return image.point(lambda v: 255 if v > cut else 0)


def _level(histogram: list[int], count: float) -> int:
    """The grey level at or below which `count` pixels lie."""
    seen = 0
    for level, n in enumerate(histogram):
        seen += n
        if seen >= count:
            return level
    return 255


def prepare_region(image: Image.Image) -> Image.Image:
    """Straighten a crop if it is visibly skewed, then make it black and white."""
    angle = estimate_skew(image)
    if abs(angle) >= _MIN_CORRECTION:
        image = image.convert("L").rotate(-angle, resample=Image.Resampling.BICUBIC, fillcolor=255)
    return binarize(image)


def prepare_page(image: Image.Image) -> Image.Image:
    """Black and white only, so word positions stay where they were on the page."""
    return binarize(image)
