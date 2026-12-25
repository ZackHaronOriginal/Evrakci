"""Finding a label on a page and placing the value region (or strip) from it.

Works on OCR words and, for the blank-gap rule and strips, on the page image. No OCR engine
is called here and nothing knows any field or label text: the labels come from the template.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from PIL import Image

from evrakci.pipeline.ocr.engine import Word
from evrakci.pipeline.ocr.preprocess import as_gray
from evrakci.pipeline.render import DPI
from evrakci.pipeline.templates.keys import bounded_distance, compare_key
from evrakci.pipeline.templates.model import Anchor

Box = tuple[int, int, int, int]

PHRASE_WORDS = 4  # a label is looked for as 1 to this many consecutive words on one line
INK_LEVEL = 128  # grey below this is ink when the page is binarised
STRIP_WIDEN = 0.15  # the strip's search band is the label widened by this share of its height
STRIP_ROW_INK = 0.05  # a row belongs to the text line when this share of its width is ink
STRIP_PAD_PX = 2


UNDERLINE_SHARE = 0.08  # a column with fewer ink pixels than this share of a line: a rule
STREAK_SHARE = 0.9  # a column inked over this share of the crop's height: a streak or border
WRAP_LINES = 6  # lines a wrapped value may go on below its range
PUNCTUATION_SHARE = 0.4  # an ink run narrower than this share of the label's height is a mark
MIN_RIGHT_MM = 2.0  # the shortest Sağında range, so the range is never empty


def QUICK_RIGHT(  # noqa: N802
    line_h_mm: float, right_edge_mm: float
) -> tuple[float, float, float, float]:
    """Sağında: the rest of the label's line, up to the search area's right edge.
    `right_edge_mm` is that edge measured from the label's right edge (a long ünvan can run
    across the whole page, so no fixed length is enough)."""
    return (1.0, -1.0, max(right_edge_mm, MIN_RIGHT_MM), line_h_mm + 1.0)


def QUICK_BELOW(  # noqa: N802
    line_h_mm: float, label_w_mm: float, right_edge_mm: float
) -> tuple[float, float, float, float]:
    """Altında: the line under the label. `right_edge_mm` is the search area's right edge
    measured from the label's right edge."""
    return (-label_w_mm, line_h_mm, right_edge_mm, line_h_mm + 12.0)


LINE_HEIGHT_MM = 4.0  # the line height a quick fill assumes when no label was measured
LABEL_WIDTH_MM = 22.0  # the label width "Altında" assumes when no label was measured


def quick_range(
    kind: str,
    search_mm: tuple[float, float, float, float],
    label_px: Box | None = None,
    dpi: int = DPI,
    line_mm: float = LINE_HEIGHT_MM,
    label_mm: float = LABEL_WIDTH_MM,
) -> tuple[float, float, float, float]:
    """The value range of a quick fill: kind "right" (Sağında) or "below" (Altında); both reach
    the search area's right edge.

    With the label's measured box `label_px` (pixels at `dpi`), its height and width are the
    label's own and the search area's right edge is measured from the label's right edge. Without
    it the label is assumed to sit at the left edge of the search area, `line_mm` high and
    `label_mm` wide (what the command line does, which has no page to measure).
    """
    if label_px is not None:
        line_mm = (label_px[3] - label_px[1]) / dpi * 25.4
        label_mm = (label_px[2] - label_px[0]) / dpi * 25.4
        right = search_mm[2] - label_px[2] / dpi * 25.4
    else:
        right = search_mm[2] - search_mm[0] - label_mm
    if kind == "right":
        return QUICK_RIGHT(round(line_mm, 2), round(right, 2))
    if kind == "below":
        return QUICK_BELOW(round(line_mm, 2), round(label_mm, 2), round(max(right, 1.0), 2))
    raise ValueError(kind)


SMALL_LINE_MM = 3.5  # a band of ink at most this tall is small text, read again on its own
BAND_MIN_PX = 4  # thinner bands are rules or specks, not text
BAND_MERGE_PX = 3  # bands this close are one line (accents above, cedillas below)
BAND_ROW_INK = 0.002  # a row is part of a band when this share of its width is ink
BAND_PAD_PX = 6
MAX_BANDS = 60  # a page of fine print is not read line by line past this many bands


def small_text_bands(gray: Image.Image, area: Box, dpi: int = DPI) -> list[Box]:
    """The lines of small text inside `area` (pixels), top to bottom: runs of inked rows at
    most SMALL_LINE_MM tall, each cut to its ink left and right and padded, within `area`.

    Whole-page OCR can garble or drop a tiny, condensed line that it reads well when given
    the line alone; these are the boxes to give it.
    """
    ink = _ink(gray, area)
    if not ink.size:
        return []
    rows = ink.sum(axis=1) > max(3, ink.shape[1] * BAND_ROW_INK)
    runs: list[list[int]] = []
    for y in np.flatnonzero(rows):
        if runs and y - runs[-1][1] <= BAND_MERGE_PX:
            runs[-1][1] = int(y) + 1
        else:
            runs.append([int(y), int(y) + 1])
    tallest = _mm(SMALL_LINE_MM, dpi)
    bands = []
    for y0, y1 in runs:
        if not BAND_MIN_PX <= y1 - y0 <= tallest:
            continue
        cols = np.flatnonzero(ink[y0:y1].any(axis=0))
        bands.append((max(area[0], area[0] + int(cols[0]) - BAND_PAD_PX),
                      max(area[1], area[1] + y0 - BAND_PAD_PX),
                      min(area[2], area[0] + int(cols[-1]) + 1 + BAND_PAD_PX),
                      min(area[3], area[1] + y1 + BAND_PAD_PX)))
    return bands[:MAX_BANDS]


TILE_ROWS, TILE_COLS = 8, 2  # a poorly read page is read again in this grid of tiles


def page_tiles(area: Box, page_size: tuple[int, int]) -> list[Box]:
    """Overlapping tiles over `area`, each an eighth of the page tall and half of it wide
    (a quarter more on every side), top to bottom. Whole-page OCR loses most of a faint
    printout of a screen (dithered grey, small bold text) that it reads in pieces. A tile
    that lies wholly in another (the remainder of an odd page size) is left out."""
    tall, wide = page_size[1] // TILE_ROWS, page_size[0] // TILE_COLS
    tiles = []
    for top in range(area[1], area[3], tall):
        for left in range(area[0], area[2], wide):
            tiles.append((max(area[0], left - wide // 4), max(area[1], top - tall // 4),
                          min(area[2], left + wide + wide // 4),
                          min(area[3], top + tall + tall // 4)))
    return [tile for tile in tiles
            if not any(other != tile and _contains(other, tile) for other in tiles)]


def _contains(outer: Box, inner: Box) -> bool:
    return (outer[0] <= inner[0] and outer[1] <= inner[1]
            and outer[2] >= inner[2] and outer[3] >= inner[3])


@dataclass(frozen=True)
class Line:
    words: tuple[Word, ...]  # left to right
    box: Box

    @property
    def center_y(self) -> float:
        return (self.box[1] + self.box[3]) / 2


@dataclass(frozen=True)
class LabelMatch:
    box: Box  # the matched words, in pixels
    edits: int  # how far the phrase was from the label (0 = exact)
    count: int  # distinct places where a label matched (more than 1: it repeats)
    label: str = ""  # the label variant that matched

    @property
    def line_height(self) -> int:
        return self.box[3] - self.box[1]


def _union(boxes: Sequence[Box]) -> Box:
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def text_lines(words: Sequence[Word]) -> list[Line]:
    """Group words into lines (vertical centres within half a word height), top to bottom."""
    ordered = sorted(words, key=lambda w: ((w.box[1] + w.box[3]) / 2, w.box[0]))
    groups: list[dict] = []
    for word in ordered:
        cy, h = (word.box[1] + word.box[3]) / 2, word.box[3] - word.box[1]
        for group in groups:
            if abs(group["cy"] - cy) < max(h, group["h"]) / 2:
                group["words"].append(word)
                break
        else:
            groups.append({"cy": cy, "h": h, "words": [word]})
    lines = []
    for group in groups:
        group["words"].sort(key=lambda w: w.box[0])
        lines.append(Line(tuple(group["words"]), _union([w.box for w in group["words"]])))
    lines.sort(key=lambda line: line.center_y)
    return lines


def _inside(box: Box, area: Box | None) -> bool:
    if area is None:
        return True
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return area[0] <= cx <= area[2] and area[1] <= cy <= area[3]


def _overlap(a: Box, b: Box) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def find_label(
    lines: Sequence[Line],
    variants: Sequence[str],
    search_px: Box | None = None,
    equivalents: Sequence[tuple[str, str]] = (),
    others: Sequence[str] = (),
) -> LabelMatch | None:
    """The label with the fewest edits; among those, the one closest to the top-left of the
    search area, in reading order.

    Every variant is searched; among equally close matches the topmost line wins, then the
    leftmost on that line. A longer variant only wins over a shorter one at the same spot.
    `search_px` is the search area in pixels (None: the whole page); only words whose centre
    lies inside it count. A phrase matches within `max(1, len(label key) // 6)` edits.
    `others` are other variables' labels: where one of them is the better match ("Eski
    Ticaret Unvanı" around "Unvan"), that place is theirs and not a match here.
    """
    own = list(variants)
    foreign = [v for v in others if v not in own]
    places = _places(_candidates(lines, own + foreign, search_px, equivalents),
                     set(own) if foreign else None)
    # the closest match wins (a header two letters off the label loses to the label itself);
    # among equally close ones, the first in reading order
    return min(places, key=lambda place: place.edits) if places else None


def _candidates(
    lines: Sequence[Line],
    variants: Sequence[str],
    search_px: Box | None,
    equivalents: Sequence[tuple[str, str]],
    strict_end: bool = True,
) -> list[tuple[int, int, int, int, int, str, Box]]:
    candidates: list[tuple[int, int, int, int, int, str, Box]] = []
    labels: list[tuple[str, str, int, int, str]] = []
    for variant in variants:
        key = compare_key(variant, equivalents)
        if key:
            labels.append((variant, key, max(1, len(key) // 6),
                           max(PHRASE_WORDS, len(variant.replace("/", " / ").split())),
                           _short_end(variant, key, equivalents) if strict_end else ""))
    if not labels:
        return candidates
    # every phrase of up to the longest label's words, keyed once for all labels
    phrases: list[tuple[int, int, str, Box]] = []  # (line, words, key, box)
    most = max(longest for *_, longest, _end in labels)
    for line_index, line in enumerate(lines):
        words = [w for w in line.words if _inside(w.box, search_px)]
        for start in range(len(words)):
            for n in range(1, min(most, len(words) - start) + 1):
                phrase = words[start:start + n]
                phrase_key = compare_key(" ".join(w.text for w in phrase), equivalents)
                if phrase_key:  # only punctuation: never a label
                    phrases.append((line_index, n, phrase_key, _union([w.box for w in phrase])))
    known: dict[tuple[str, str], int] = {}  # "Unvan" and "Unvan:" share one key
    for variant, key, allow, longest, end in labels:
        for line_index, n, phrase_key, box in phrases:
            if n > longest or abs(len(phrase_key) - len(key)) > allow:
                continue
            edits = known.get((phrase_key, key))
            if edits is None:
                edits = known[phrase_key, key] = bounded_distance(phrase_key, key, allow)
            if edits <= allow and (
                    not end or bounded_distance(phrase_key[-len(end):], end, 1) <= 1):
                candidates.append((line_index, box[0], -len(key), edits, n, variant, box))
    return candidates


SHORT_WORD = 3


def _short_end(label: str, key: str, equivalents: Sequence[tuple[str, str]]) -> str:
    """The key of a label's short last word ("No"), or "". A long label's allowed edits could
    swallow it whole, and "Ticaret Sicili" in a heading would pass for "Ticaret Sicil No"."""
    words = [k for word in label.split() if (k := compare_key(word, equivalents))]
    if len(words) < 2 or len(words[-1]) > SHORT_WORD or not key.endswith(words[-1]):
        return ""
    return words[-1]


def _places(candidates: list[tuple[int, int, int, int, int, str, Box]],
            own: set[str] | None = None) -> list[LabelMatch]:
    """The distinct places a label matched, best first (reading order)."""
    candidates.sort()
    places: list[tuple[Box, int, str]] = []
    for *rest, variant, box in candidates:
        if not any(_overlap(box, seen) for seen, _, _ in places):
            places.append((box, rest[3], variant))
    if own is not None:  # a place taken by a longer label of another variable is not ours
        places = [place for place in places if place[2] in own]
    return [LabelMatch(box, edits, len(places), variant) for box, edits, variant in places]


def label_places(
    lines: Sequence[Line],
    variants: Sequence[str],
    search_px: Box | None = None,
    equivalents: Sequence[tuple[str, str]] = (),
    strict_end: bool = True,
) -> list[LabelMatch]:
    """Every distinct place where a label matched (what `find_label`'s count counts), in
    reading order. Without `strict_end` a label's short last word ("No") may be missing:
    for hiding text, where a place too many is better than one missed."""
    return _places(_candidates(lines, variants, search_px, equivalents, strict_end))


def _mm(value: float, dpi: int) -> int:
    return round(value / 25.4 * dpi)


def _clip(box: tuple[int, int, int, int], size: tuple[int, int]) -> Box | None:
    x0, y0, x1, y1 = max(0, box[0]), max(0, box[1]), min(size[0], box[2]), min(size[1], box[3])
    if x0 >= x1 or y0 >= y1:
        return None
    return x0, y0, x1, y1


def _ink(gray: Image.Image, box: Box) -> np.ndarray:
    """Binarised crop: True where there is ink."""
    return np.asarray(as_gray(gray.crop(box))) < INK_LEVEL


def _first_wide_gap(columns: np.ndarray, gap_px: int, min_ink_px: int = 1) -> int | None:
    """Index where the first run of blank columns wider than `gap_px` begins, after ink was
    seen; None when there is no such run. Ink counts as seen once a run of inked columns is
    at least `min_ink_px` wide: a colon or a speck after the label does not start the rule."""
    seen, run_start, ink_run = False, 0, 0
    for x, inked in enumerate(columns):
        if inked:
            ink_run += 1
            run_start = x + 1
            if ink_run >= min_ink_px:
                seen = True
        else:
            ink_run = 0
            if seen and x - run_start + 1 > gap_px:
                return run_start
    return None


def value_region(
    match: LabelMatch,
    anchor: Anchor,
    page_size: tuple[int, int],
    dpi: int = DPI,
    gray: Image.Image | None = None,
) -> Box | None:
    """The value region in pixels: `anchor.range_mm` measured from the label (x from its right
    edge, y from the top of its line), clipped to the page; None when wholly outside it.

    For a range starting right of the label (x0 >= 0) and when the page image `gray` is
    given, the region also ends at the first blank gap wider than `anchor.gap_mm` after ink
    was seen, so a second column far to the right is not read as part of the value.
    """
    rx0, ry0, rx1, ry1 = anchor.range_mm
    label = match.box
    box = _clip((label[2] + _mm(rx0, dpi), label[1] + _mm(ry0, dpi),
                 label[2] + _mm(rx1, dpi), label[1] + _mm(ry1, dpi)), page_size)
    if box is None or gray is None or rx0 < 0:
        return box
    bottom = _wrapped_bottom(gray, match, box)
    if bottom > box[3]:  # the value goes on below: the whole range width, every line
        return box[0], box[1], box[2], bottom
    cut = _first_wide_gap(_text_columns(_ink(gray, box), match.line_height),
                          _mm(anchor.gap_mm, dpi), round(PUNCTUATION_SHARE * match.line_height))
    return box if cut is None else (box[0], box[1], box[0] + cut, box[3])


def _text_columns(ink: np.ndarray, line_height: int,
                  tall: np.ndarray | None = None) -> np.ndarray:
    """Columns of a binarised crop that hold text: a few ink pixels at least (an underline
    is one thin run) and not inked from top to bottom (a scanner streak, a table border).
    Streaks are judged on `tall` when given: a crop as tall as its text line is filled by
    the text itself."""
    least = max(1, round(UNDERLINE_SHARE * line_height))
    tall = ink if tall is None else tall
    streak = tall.sum(axis=0) >= STREAK_SHARE * max(1, tall.shape[0])
    return (ink.sum(axis=0) >= least) & ~streak


def _text_rows(ink: np.ndarray, least: int) -> np.ndarray:
    """Rows of a binarised crop that hold text: at least `least` ink pixels (a scanner's
    vertical streak, a few pixels wide, does not make a row text)."""
    return ink.sum(axis=1) >= least


def _wrapped_bottom(gray: Image.Image, match: LabelMatch, box: Box) -> int:
    """The bottom of a value that wraps onto the lines below its range: a line follows when
    it starts within about a line's spacing of the one before and nothing is written in the
    label's column beside it (where the next label would stand). At most WRAP_LINES lines
    are added; `box[3]` when none is."""
    label, tall = match.box, max(1, match.line_height)
    least = max(4, tall // 2)
    bottom = box[3]
    for _ in range(WRAP_LINES):
        area = _clip((label[0], bottom, box[2], bottom + 3 * tall), gray.size)
        if area is None:
            break
        ink = _ink(gray, area)
        split = min(max(0, box[0] - area[0]), ink.shape[1])
        rows = np.flatnonzero(_text_rows(ink[:, split:], least))
        if rows.size == 0 or rows[0] > tall:  # no line close below
            break
        start = end = int(rows[0])
        while end + 1 < ink.shape[0] and end - start < 2 * tall and (
                end + 1 in rows or end + 2 in rows):
            end += 1
        if _text_rows(ink[start:end + 1, :split], least).any():  # a new label starts here
            break
        bottom = area[1] + end + 1 + STRIP_PAD_PX
    return min(bottom, gray.size[1])


def _line_rows(rows: np.ndarray, centre: int, height: int) -> tuple[int, int]:
    """First and last+1 row of the contiguous run of inked rows around `centre` (the nearest
    run when the centre row itself is blank); the whole band when no row is inked."""
    if not rows.size:
        return 0, height
    at = int(np.argmin(np.abs(rows - centre)))
    lo = hi = at
    while lo > 0 and rows[lo - 1] == rows[lo] - 1:
        lo -= 1
    while hi < rows.size - 1 and rows[hi + 1] == rows[hi] + 1:
        hi += 1
    return int(rows[lo]), int(rows[hi]) + 1


def strip_region(gray: Image.Image, match: LabelMatch, region: Box, gap_px: int) -> Box:
    """The strip of section 4.1: the label's own text line, measured, and as far right as the
    text goes within `region`.

    Height: the label box widened by 15 % of its height; rows whose ink exceeds 5 % of the
    region's width give the line, plus 2 px (the whole band when no row has that much ink).
    End: the first run of blank columns wider than `gap_px` after ink, else the region's
    right end.
    """
    label = match.box
    pad = round(match.line_height * STRIP_WIDEN)
    band = _clip((region[0], label[1] - pad, region[2], label[3] + pad), gray.size)
    if band is None:
        return region
    ink = _ink(gray, band)
    rows = np.flatnonzero(ink.sum(axis=1) > (band[2] - band[0]) * STRIP_ROW_INK)
    first, last = _line_rows(rows, (label[1] + label[3]) // 2 - band[1], ink.shape[0])
    top = max(0, band[1] + first - STRIP_PAD_PX)
    bottom = min(gray.size[1], band[1] + last + STRIP_PAD_PX)
    cut = _first_wide_gap(_text_columns(ink[first:last], match.line_height, ink), gap_px,
                          round(PUNCTUATION_SHARE * match.line_height))
    end = region[2] if cut is None else min(region[2], band[0] + cut + STRIP_PAD_PX)
    return region[0], top, end, bottom
