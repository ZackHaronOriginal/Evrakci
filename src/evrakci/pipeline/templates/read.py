"""Read a document's variables with a template.

For each variable, sections are tried in the order the user listed them; the first
confident reading wins. If none is confident, the variable is flagged, its value is left
empty, and every reading is kept so the reviewer can choose.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass

from PIL import Image

from evrakci.pipeline.ocr.engine import OcrEngine, Word
from evrakci.pipeline.ocr.metrics import normalize
from evrakci.pipeline.ocr.preprocess import as_gray, line_height
from evrakci.pipeline.render import DPI, mm_box_to_pixels
from evrakci.pipeline.templates.keys import compare_key, distance
from evrakci.pipeline.templates.label_lists import resolved_labels
from evrakci.pipeline.templates.locate import (
    Box,
    LabelMatch,
    Line,
    find_label,
    label_places,
    page_tiles,
    small_text_bands,
    strip_region,
    text_lines,
    value_region,
)
from evrakci.pipeline.templates.model import Section, Template, TemplateError
from evrakci.pipeline.templates.shapes import matches, shape_problem, shape_suggestion
from evrakci.pipeline.templates.values import SectionReading, VariableValue, strip_suffix

__all__ = ["NO_PAGE", "OUTSIDE", "ExampleWeakness", "LabelFinding", "SectionReading",
           "VariableValue", "flagged_count", "read_document", "sensitive_pages",
           "sensitive_regions", "tried", "weakest_examples"]

NO_PAGE = "Bu örnekte böyle bir sayfa yok. Kutunun sayfasını değiştirin."
OUTSIDE = "Kutu sayfanın dışında. Kutuyu sayfa içine taşıyın."


def _page_index(section: Section, page_count: int) -> int | None:
    index = section.page - 1 if section.page > 0 else page_count + section.page
    return index if 0 <= index < page_count else None


LEADING_DEBRIS = ":-. |_—–'‘’\"!"  # layout left over from the label, not field values
# a stray colon, a table border or the end of an underline after a value (not ".": "A.Ş.")
TRAILING_DEBRIS = ": |_—–-"
REPEATED = "Etiket birden çok yerde bulundu"
NO_VALUE = "Etiketin yanında yazı yok."
EDIT_PENALTY = 0.1  # per edit the label match was off
REPEAT_FACTOR = 0.9  # the label appears more than once in the search area


@dataclass(frozen=True)
class LabelFinding:
    """Where a label section found its label: reported by `read_document` for `sablon test`."""

    key: str  # the variable's permanent key
    section: int  # from 0
    page: int  # from 1, in this document
    text: str  # the words matched
    region: Box | None  # the area the value was read from, in pixels (None: nothing to read)
    label: Box | None = None  # where the label was found, in pixels


# A box drawn closely around a value often cuts the tops, bottoms and ends of its letters.
# The read takes this much of a text line's height around it; the slivers of neighbouring
# lines this brings in are left out by the engine (drop_cut_fragments). Sideways it stays
# under the gap between words, so the next word does not come in.
ROOM_Y = 0.35
ROOM_X = 0.15


def with_room(page: Image.Image, box: Box) -> Box:
    """`box` grown by a little of its text's line height, within the page; a box without
    text is left as it is."""
    tall = line_height(page.crop(box))
    if tall is None:
        return box
    dx, dy = round(ROOM_X * tall), round(ROOM_Y * tall)
    return (max(0, box[0] - dx), max(0, box[1] - dy),
            min(page.width, box[2] + dx), min(page.height, box[3] + dy))


BandLines = Callable[[Box], Iterator[list[Line]]]  # the small-text lines of a search area


def _band_lines(engine: OcrEngine, page: Image.Image, bands: Sequence[Box]) -> list[list[Line]]:
    """The lines of each band of the page, each band read on its own, in page pixels."""
    crops = [page.crop(band) for band in bands]
    if hasattr(engine, "read_blocks"):
        found = engine.read_blocks(crops)
    else:
        read = getattr(engine, "read_block", None) or engine.read_page
        found = [read(crop) for crop in crops]
    return [text_lines([Word(w.text, (w.box[0] + x, w.box[1] + y, w.box[2] + x, w.box[3] + y),
                             w.confidence) for w in words])
            for (x, y, _, _), words in zip(bands, found, strict=True)]


POOR_READ_SHARE = 0.5  # a page whose words are mostly unsure was read poorly
SURE_WORD = 0.6


def poorly_read(lines: list[Line]) -> bool:
    """Most of the page's words are unsure (a faint printout of a screen). A page with no
    words at all is blank, not poorly read."""
    words = [w for line in lines for w in line.words]
    sure = sum(w.confidence >= SURE_WORD for w in words)
    return bool(words) and sure < POOR_READ_SHARE * len(words)


def _other_labels(section: Section, template: Template) -> list[str]:
    """The labels of the other variables' label sections (their own lists only)."""
    return [label for variable in template.variables
            if all(mine is not section for mine in variable.sections)
            for other in variable.sections if other.anchor is not None
            for label in other.anchor.labels]


def _before_next_label(region: Box, match, lines: list[Line], labels: list[str],
                       template: Template) -> Box | None:
    """`region` ended before the next label on the label's own line (a table row or a form
    line holds several fields: "MERSİS NUMARASI 0123… TİCARET SİCİL NO 7788")."""
    top, bottom = match.box[1], match.box[3]
    starts = [place.box[0] for place in label_places(lines, labels, None, template.equivalents)
              if place.box[0] > max(match.box[2], region[0])
              and place.box[1] < bottom and place.box[3] > top]
    if not starts or min(starts) >= region[2]:
        return region
    end = min(starts) - 1
    return (region[0], region[1], end, region[3]) if end > region[0] else None


def _find(section: Section, page: Image.Image, lines: list[Line], labels: list[str],
          template: Template, bands: BandLines | None = None
          ) -> tuple[LabelMatch | None, list[Line]]:
    """The label and the lines it was found in. The whole-page words are tried first; when
    the label is not there, each line of small text in the search area is read on its own
    (whole-page OCR garbles tiny, condensed text that it reads well alone)."""
    search = mm_box_to_pixels(section.box_mm, page.size)
    if search is None:
        return None, lines
    others = _other_labels(section, template)
    match = find_label(lines, labels, search, template.equivalents, others)
    if match is None and bands is not None:
        for band in bands(search):
            match = find_label(band, labels, search, template.equivalents, others)
            if match is not None:
                return match, band
    return match, lines


def _value_box(section: Section, match: LabelMatch, page: Image.Image) -> Box | None:
    """The pixel area a label section's value is read from: its value region, or strip."""
    anchor = section.anchor
    gray = as_gray(page)
    if anchor.strip:
        region = value_region(match, anchor, page.size)
        if region is not None:
            region = strip_region(gray, match, region, round(anchor.gap_mm / 25.4 * DPI))
        return region
    return value_region(match, anchor, page.size, gray=gray)


def _matched_text(lines: list[Line], box: Box) -> str:
    words = [w for line in lines for w in line.words
             if box[0] <= (w.box[0] + w.box[2]) / 2 <= box[2]
             and box[1] <= (w.box[1] + w.box[3]) / 2 <= box[3]]
    return " ".join(w.text for w in sorted(words, key=lambda w: (w.box[1], w.box[0])))


def own_part(text: str, label: str, labels: list[str],
             equivalents: Sequence[tuple[str, str]]) -> str:
    """The variable's own part of a value read after a combined label such as "A/B": the
    value is split on "/" too, and the part in the place of the label part that is closest
    to the variable's other labels is kept. Anything else is returned unchanged."""
    parts = [p.strip() for p in label.split("/")]
    values = [v.strip(TRAILING_DEBRIS) for v in text.split("/")]
    own = [compare_key(other, equivalents) for other in labels if "/" not in other]
    if len(parts) < 2 or len(values) != len(parts) or not own:
        return text
    keys = [compare_key(part, equivalents) for part in parts]
    best = min(range(len(parts)), key=lambda i: min(distance(keys[i], o) for o in own))
    return values[best]


def _read_label(section: Section, number: int, page: Image.Image, lines: list[Line],
                template: Template, engine: OcrEngine, lists, report=None,
                bands: BandLines | None = None) -> SectionReading:
    anchor = section.anchor
    missing = None  # why the named shared list could not be used
    try:
        labels = resolved_labels(anchor, lists if lists is not None else {})
    except TemplateError as error:  # shared list not available: never a crash
        labels, missing = list(anchor.labels), str(error)
        if not labels:
            return SectionReading(number, "", 0.0, missing)
    match, lines = _find(section, page, lines, labels, template, bands)
    if match is None:
        return SectionReading(number, "", 0.0, missing or
                              "Etiket bulunamadı: " + ", ".join(labels))
    region = _value_box(section, match, page)
    if region is not None:
        region = _before_next_label(region, match, lines,
                                    labels + _other_labels(section, template), template)
    if report is not None:
        report(_matched_text(lines, match.box), region, match.box)
    result = engine.read_region(page.crop(region)) if region is not None else None
    text = (normalize(result.text).lstrip(LEADING_DEBRIS).rstrip(TRAILING_DEBRIS)
            if result is not None else "")
    text = own_part(text, match.label, labels, template.equivalents)
    if not text:
        return SectionReading(number, "", 0.0, NO_VALUE)
    confidence = result.confidence * (1 - EDIT_PENALTY * match.edits)
    if match.count > 1:
        confidence *= REPEAT_FACTOR
    return SectionReading(number, text, confidence,
                          missing or (REPEATED if match.count > 1 else None))


def read_document(
    template: Template,
    page_count: int,
    page_image: Callable[[int], Image.Image],
    engine: OcrEngine,
    lists=None,
    on_label: Callable[[LabelFinding], None] | None = None,
    on_lines: Callable[[int, list[Line]], None] | None = None,
) -> dict[str, VariableValue]:
    """The document's values. `on_lines` gets the text lines of each page (from 0) that was
    read as a whole, which is done for label sections only."""
    images: dict[int, Image.Image] = {}
    page_lines: dict[int, list[Line]] = {}  # page words, OCR'd once per page

    def lines_of(index: int, page: Image.Image) -> list[Line]:
        if index not in page_lines:
            page_lines[index] = text_lines(engine.read_page(page))
            if on_lines is not None:
                on_lines(index, page_lines[index])
        return page_lines[index]

    def image(index: int) -> Image.Image:
        if index not in images:
            images[index] = page_image(index)
        return images[index]

    band_lines: dict[tuple[int, Box], list[Line]] = {}  # each band OCR'd once per page
    grays: dict[int, Image.Image] = {}

    def bands_of(index: int, page: Image.Image) -> BandLines:
        def lines_in(search: Box) -> Iterator[list[Line]]:
            if index not in grays:
                grays[index] = as_gray(page)
            bands = small_text_bands(grays[index], search)
            if poorly_read(lines_of(index, page)):
                bands += page_tiles(search, page.size)
            # an engine that reads many at once gets them all, others one as it is asked for
            at_once = max(1, len(bands)) if hasattr(engine, "read_blocks") else 1
            for start in range(0, len(bands), at_once):
                batch = bands[start:start + at_once]
                new = [band for band in batch if (index, band) not in band_lines]
                if new:
                    band_lines.update(zip([(index, band) for band in new],
                                          _band_lines(engine, page, new), strict=True))
                for band in batch:
                    yield band_lines[index, band]
        return lines_in

    values = {}

    def clean(text: str, on: bool) -> str:
        return strip_suffix(text, template.strip_suffixes) if on else text

    # Values are keyed by each variable's permanent key, so renaming never loses them.
    for variable in template.variables:
        readings: list[SectionReading] = []
        chosen: SectionReading | None = None
        for number, section in enumerate(variable.sections):
            index = _page_index(section, page_count)
            if index is None:
                readings.append(SectionReading(number, "", 0.0, NO_PAGE))
                continue
            page = image(index)
            if section.anchor is not None:
                def report(text, region, label, key=variable.key, number=number, index=index):
                    on_label(LabelFinding(key, number, index + 1, text, region, label))

                reading = _read_label(section, number, page, lines_of(index, page),
                                      template, engine, lists,
                                      report if on_label is not None else None,
                                      bands_of(index, page))
                text, confidence, problem = reading.text, reading.confidence, reading.problem
            else:
                box = mm_box_to_pixels(section.box_mm, page.size)
                if box is None:
                    readings.append(SectionReading(number, "", 0.0, OUTSIDE))
                    continue
                result = engine.read_region(page.crop(with_room(page, box)))
                text, confidence, problem = normalize(result.text), result.confidence, None
            confident = bool(text) and confidence >= template.min_confidence
            # the shape judges the stored (cleaned) value, as grouping and export do
            if confident and not matches(clean(text, variable.strip_suffixes),
                                         variable.shapes):
                confident = False
                problem = shape_problem(variable.shapes)
            reading = SectionReading(number, text, confidence, problem)
            readings.append(reading)
            if confident:
                chosen = reading
                break
        if chosen is not None:
            values[variable.key] = VariableValue(
                clean(chosen.text, variable.strip_suffixes), chosen.confidence,
                chosen.section, False, "", tuple(readings),
            )
        else:
            read = sorted((r for r in readings if r.text), key=lambda r: -r.confidence)
            suggestion = clean(read[0].text, variable.strip_suffixes) if read else ""
            for r in read:
                fixed = shape_suggestion(clean(r.text, variable.strip_suffixes),
                                         variable.shapes)
                if fixed:
                    suggestion = fixed
                    break
            values[variable.key] = VariableValue(
                "", 0.0, None, True, suggestion, tuple(readings)
            )
    return values


SENSITIVE_PAD_MM = 1.0  # a sensitive area is widened by this much, so no letter is cut in two


def sensitive_pages(template: Template, page_count: int) -> set[int]:
    """The pages (from 0) of a document with `page_count` pages that the template's sensitive
    ("Hassas alan") sections are on."""
    return {index for variable in template.variables for section in variable.sections
            if section.sensitive
            for index in [_page_index(section, page_count)] if index is not None}


def sensitive_regions(
    template: Template,
    page_count: int,
    page_image: Callable[[int], Image.Image],
    engine: OcrEngine,
    lists=None,
) -> dict[int, list[Box] | None]:
    """The areas of the template's sensitive ("Hassas alan") sections, per page (from 0), in
    pixels of the page image: for every place the label is found, the section's whole value
    range (`range_mm`, clipped to the page; never narrowed like a reading is), widened by
    SENSITIVE_PAD_MM. A page where a label was not found, could not be looked for, or gives
    no area maps to None: its area is unknown, so its text is withheld. Every page a
    sensitive section is on is in the result."""
    found: dict[int, list[Box] | None] = {}
    lines: dict[int, list[Line]] = {}
    pad = round(SENSITIVE_PAD_MM / 25.4 * DPI)
    for variable in template.variables:
        for section in variable.sections:
            index = _page_index(section, page_count) if section.sensitive else None
            if index is None or (index in found and found[index] is None):
                continue
            try:
                page = page_image(index)
                if index not in lines:
                    lines[index] = text_lines(engine.read_page(page))
                try:
                    labels = resolved_labels(section.anchor, lists if lists is not None else {})
                except TemplateError:
                    labels = list(section.anchor.labels)
                search = mm_box_to_pixels(section.box_mm, page.size)
                places = (label_places(lines[index], labels, search, template.equivalents)
                          if labels and search else [])
                if places:  # looser matches only add places: one alone may be a heading
                    places += label_places(lines[index], labels, search, template.equivalents,
                                           strict_end=False)
                regions = [value_region(match, section.anchor, page.size) for match in places]
            except Exception:  # noqa: BLE001 - the area is unknown: the page is withheld
                regions = []
            if not regions or any(region is None for region in regions):
                found[index] = None
                continue
            boxes = found.setdefault(index, [])
            for region in regions:
                area = (max(0, region[0] - pad), max(0, region[1] - pad),
                        min(page.width, region[2] + pad), min(page.height, region[3] + pad))
                if area not in boxes:
                    boxes.append(area)
    return found


def tried(value: VariableValue) -> bool:
    """False for a variable nothing was read for (it has no box yet): no section was tried,
    so "Kontrol" would be a false alarm."""
    return bool(value.readings) or bool(value.value) or bool(value.suggestion)


def flagged_count(values: dict[str, VariableValue]) -> int:
    """Reads that need a check (a variable with no box was not read and is not counted)."""
    return sum(1 for v in values.values() if v.flagged and tried(v))


@dataclass(frozen=True)
class ExampleWeakness:
    """One example document that has reads needing a check."""

    number: int
    flagged: int
    lowest_confidence: float  # best reading of the least sure flagged variable (0 to 1)


def _best_confidence(value: VariableValue) -> float:
    return max((r.confidence for r in value.readings if r.text), default=0.0)


def weakest_examples(results: dict[int, dict[str, VariableValue]],
                     limit: int | None = None) -> list[ExampleWeakness]:
    """The examples with reads that need a check, worst first: most flagged reads, then the
    lowest confidence, then the example number. Examples with none are left out."""
    weak = []
    for number, values in results.items():
        flagged = [v for v in values.values() if v.flagged and tried(v)]
        if flagged:
            weak.append(ExampleWeakness(number, len(flagged),
                                        min(_best_confidence(v) for v in flagged)))
    weak.sort(key=lambda w: (-w.flagged, w.lowest_confidence, w.number))
    return weak if limit is None else weak[:limit]
