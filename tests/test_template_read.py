from dataclasses import replace

import pytest
from conftest import needs_tesseract
from fakes import render_line
from PIL import Image

from evrakci.pipeline.ocr.engine import Reading
from evrakci.pipeline.templates.model import Section, Template
from evrakci.pipeline.templates.read import read_document, sensitive_regions

A4 = (2480, 3508)  # 300 dpi


def read_by_name(template, *args):
    """read_document keys values by variable key; tests look them up by name."""
    names = template.names_by_key()
    return {names[key]: value for key, value in read_document(template, *args).items()}


class SizeEngine:
    """Answers by crop size: lets tests decide what each section 'reads'."""

    name = "fake"

    def __init__(self, answers):
        self.answers = answers
        self.calls = 0

    def available(self):
        return None

    def read_region(self, image):
        self.calls += 1
        return Reading(*self.answers.get(image.size, ("", 0.0)))


def px(mm):
    return round(mm / 25.4 * 300)


def blank(_index):
    return Image.new("L", A4, 255)


def template(*sections, required=False):
    t = Template(id="t", name="T")
    t.add_variable("Ünvan", required=required)
    for s in sections:
        t.add_section("Ünvan", s)
    return t


def test_first_confident_variant_wins():
    small = Section(1, (10.0, 10.0, 50.0, 20.0))
    wide = Section(1, (10.0, 10.0, 110.0, 20.0))
    engine = SizeEngine(
        {
            (px(50) - px(10), px(20) - px(10)): ("ÖRNEK", 0.40),
            (px(110) - px(10), px(20) - px(10)): ("Örnek Ltd.", 0.93),
        }
    )
    value = read_by_name(template(small, wide), 1, blank, engine)["Ünvan"]
    assert value.value == "Örnek Ltd." and value.section == 1 and not value.flagged
    assert [r.text for r in value.readings] == ["ÖRNEK", "Örnek Ltd."]


def test_stops_at_first_confident():
    first = Section(1, (10.0, 10.0, 50.0, 20.0))
    second = Section(1, (10.0, 10.0, 110.0, 20.0))
    engine = SizeEngine({(px(50) - px(10), px(20) - px(10)): ("Örnek", 0.95)})
    value = read_by_name(template(first, second), 1, blank, engine)["Ünvan"]
    assert value.section == 0 and engine.calls == 1 and len(value.readings) == 1


def test_none_confident_flagged_with_suggestion():
    a = Section(1, (10.0, 10.0, 50.0, 20.0))
    b = Section(1, (10.0, 10.0, 110.0, 20.0))
    engine = SizeEngine(
        {
            (px(50) - px(10), px(20) - px(10)): ("Ornek", 0.30),
            (px(110) - px(10), px(20) - px(10)): ("Örnek", 0.55),
        }
    )
    value = read_by_name(template(a, b), 1, blank, engine)["Ünvan"]
    assert value.flagged and value.value == "" and value.suggestion == "Örnek"
    assert value.section is None and len(value.readings) == 2


def test_last_page_and_missing_page():
    last = Section(-1, (10.0, 10.0, 50.0, 20.0))
    third = Section(3, (10.0, 10.0, 50.0, 20.0))
    seen = []

    def page(index):
        seen.append(index)
        return blank(index)

    engine = SizeEngine({(px(50) - px(10), px(20) - px(10)): ("X", 0.9)})
    assert read_by_name(template(last), 2, page, engine)["Ünvan"].value == "X"
    assert seen == [1]
    value = read_by_name(template(third), 2, page, engine)["Ünvan"]
    assert value.flagged
    assert value.readings[0].problem == (
        "Bu örnekte böyle bir sayfa yok. Kutunun sayfasını değiştirin.")


def test_box_outside_page():
    outside = Section(1, (230.0, 10.0, 260.0, 20.0))
    value = read_by_name(template(outside), 1, blank, SizeEngine({}))["Ünvan"]
    assert value.flagged
    assert value.readings[0].problem == "Kutu sayfanın dışında. Kutuyu sayfa içine taşıyın."


def test_variable_without_sections():
    value = read_by_name(template(), 1, blank, SizeEngine({}))["Ünvan"]
    assert value.flagged and value.readings == ()


@needs_tesseract
def test_real_tesseract_reads_box():
    from evrakci.pipeline.ocr.tesseract import default_engine

    page = Image.new("L", A4, 255)
    page.paste(render_line("Örnek Kayıt 2026", 60), (px(20), px(30)))
    t = template(Section(1, (15.0, 25.0, 150.0, 45.0)))
    value = read_by_name(t, 1, lambda i: page, default_engine())["Ünvan"]
    assert value.value == "Örnek Kayıt 2026" and value.confidence > 0.7


# -- weakest examples first (I-28) --------------------------------------------------------------
def _weak_value(*confidences, flagged=True):
    from evrakci.pipeline.templates.values import SectionReading, VariableValue

    readings = tuple(SectionReading(i, "x", c) for i, c in enumerate(confidences))
    return VariableValue("" if flagged else "x", 0.0 if flagged else 0.95, None, flagged,
                         "x" if flagged else "", readings)


def test_weakest_examples_are_ordered_by_flagged_count_then_lowest_confidence():
    from evrakci.pipeline.templates.read import ExampleWeakness, weakest_examples

    results = {
        1: {"a": _weak_value(0.6)},
        2: {"a": _weak_value(0.5), "b": _weak_value(0.3)},
        3: {"a": _weak_value(0.2)},
        4: {"a": _weak_value(0.9, flagged=False)},
    }
    got = weakest_examples(results)
    assert got == [ExampleWeakness(2, 2, 0.3), ExampleWeakness(3, 1, 0.2),
                   ExampleWeakness(1, 1, 0.6)]  # example 4 has nothing to check: left out
    assert [w.number for w in weakest_examples(results, limit=2)] == [2, 3]


def test_weakest_examples_break_a_full_tie_by_example_number():
    from evrakci.pipeline.templates.read import weakest_examples

    results = {5: {"a": _weak_value(0.4)}, 2: {"a": _weak_value(0.4)}, 9: {"a": _weak_value(0.4)}}
    assert [w.number for w in weakest_examples(results)] == [2, 5, 9]


def test_weakest_examples_use_the_best_reading_of_a_flagged_variable():
    from evrakci.pipeline.templates.read import weakest_examples

    got = weakest_examples({1: {"a": _weak_value(0.2, 0.55)}})
    assert got[0].lowest_confidence == 0.55  # the reading it would suggest, not the worst box


def test_a_variable_with_no_box_is_not_counted_as_weak():
    from evrakci.pipeline.templates.read import flagged_count, weakest_examples
    from evrakci.pipeline.templates.values import VariableValue

    nothing = VariableValue("", 0.0, None, True)  # no box: nothing was tried
    assert flagged_count({"k": nothing}) == 0
    assert weakest_examples({1: {"k": nothing}, 2: {}}) == []


def _two_sections():
    a = Section(1, (10.0, 10.0, 50.0, 20.0))
    b = Section(1, (10.0, 10.0, 110.0, 20.0))
    sizes = ((px(50) - px(10), px(20) - px(10)), (px(110) - px(10), px(20) - px(10)))
    return a, b, sizes


def test_reading_failing_every_shape_is_flagged_and_next_section_tried():
    a, b, (sa, sb) = _two_sections()
    t = template(a, b)
    t.add_shape("Ünvan", "###")
    t.add_shape("Ünvan", "####")
    engine = SizeEngine({sa: ("12", 0.95), sb: ("1234", 0.90)})
    value = read_by_name(t, 1, blank, engine)["Ünvan"]
    assert value.value == "1234" and value.section == 1 and not value.flagged
    assert value.readings[0].problem == "Biçime uymuyor: ###, ####"
    assert engine.calls == 2


def test_all_sections_failing_shapes_flags_with_shape_suggestion():
    a, b, (sa, sb) = _two_sections()
    t = template(a, b)
    t.add_shape("Ünvan", "####")
    engine = SizeEngine({sa: ("12O4", 0.95), sb: ("zz", 0.99)})
    value = read_by_name(t, 1, blank, engine)["Ünvan"]
    assert value.flagged and value.value == "" and value.suggestion == "1204"


def test_failing_shapes_without_fix_keeps_best_reading_suggestion():
    a, b, (sa, sb) = _two_sections()
    t = template(a, b)
    t.add_shape("Ünvan", "###")
    engine = SizeEngine({sa: ("abc", 0.95)})
    value = read_by_name(t, 1, blank, engine)["Ünvan"]
    assert value.flagged and value.suggestion == "abc"


def test_empty_shapes_change_nothing():
    a, b, (sa, sb) = _two_sections()
    engine = SizeEngine({sa: ("whatever", 0.95)})
    value = read_by_name(template(a, b), 1, blank, engine)["Ünvan"]
    assert value.value == "whatever" and not value.flagged and engine.calls == 1


# -- label sections ---------------------------------------------------------------------------

from evrakci.pipeline.ocr.engine import Word  # noqa: E402
from evrakci.pipeline.templates.label_lists import LabelListStore  # noqa: E402
from evrakci.pipeline.templates.model import Anchor  # noqa: E402


class LabelEngine:
    """Fixed page words; every region read answers `region_text`."""

    name = "fake"

    def __init__(self, words, region_text=("Örnek A.Ş.", 0.9)):
        self.words = words
        self.region_text = region_text
        self.page_calls = 0
        self.regions = []

    def available(self):
        return None

    def read_page(self, image):
        self.page_calls += 1
        return list(self.words)

    def read_region(self, image):
        self.regions.append(image.size)
        return Reading(*self.region_text)


def w(text, x, y, width=200):
    return Word(text, (x, y, x + width, y + 40), 0.9)


def label_template(*labels, shared=None, search=(0.0, 0.0, 210.0, 297.0), strip=False,
                   extra_sections=()):
    t = Template(id="t", name="T")
    t.add_variable("Ünvan")
    t.add_section("Ünvan", Section(
        1, search, anchor=Anchor(list(labels), shared, (1.0, -1.0, 80.0, 6.0), strip=strip)))
    for s in extra_sections:
        t.add_section("Ünvan", s)
    return t


def test_label_section_reads_the_region_next_to_the_label():
    engine = LabelEngine([w("Şube", 300, 400, 120), w("Ünvanı:", 430, 400, 180)])
    t = label_template("Şube Ünvanı:")
    value = read_by_name(t, 1, blank, engine)["Ünvan"]
    assert value.value == "Örnek A.Ş." and not value.flagged and value.section == 0
    assert engine.page_calls == 1 and len(engine.regions) == 1
    assert value.readings[0].problem is None


def test_every_sensitive_place_is_covered_even_without_the_labels_no():
    """Reading a value needs the "No" of "Ticaret Sicil No"; hiding one does not."""
    full = [w("Ticaret", 300, 400), w("Sicil", 510, 400, 120), w("No", 640, 400, 60)]
    cut = [w("Ticaret", 300, 800), w("Sicil", 510, 800, 120), w("4711", 900, 800, 100)]
    t = label_template("Ticaret Sicil No")
    t.variables[0].sections[0] = replace(t.variables[0].sections[0], sensitive=True)

    def areas(words):
        return sensitive_regions(t, 1, blank, LabelEngine(words))[0]

    def covered(words, box):
        return any(a[0] <= box[0] and a[1] <= box[1] and a[2] >= box[2] and a[3] >= box[3]
                   for a in areas(words))

    assert covered(full + cut, (900, 800, 1000, 840))
    # the value's place by the full label is covered, whatever else matches on the same spot
    assert set(areas(full)) <= set(areas(full + cut))
    # such a match alone may be a heading: the label was not found, the page is withheld
    assert areas(cut) is None


def test_page_words_are_read_once_per_page_for_every_label_section():
    engine = LabelEngine([w("Şube", 300, 400, 120)], ("", 0.0))
    t = label_template("Şube")
    t.add_variable("Adres")
    t.add_section("Adres", Section(1, (0.0, 0.0, 210.0, 297.0),
                                   anchor=Anchor(["Şube"], None, (1.0, -1.0, 80.0, 6.0))))
    t.add_section("Adres", Section(2, (0.0, 0.0, 210.0, 297.0),
                                   anchor=Anchor(["Şube"], None, (1.0, -1.0, 80.0, 6.0))))
    read_document(t, 2, blank, engine)
    assert engine.page_calls == 2  # one per page index, not per section


def test_box_only_template_never_reads_the_page():
    class NoPage(SizeEngine):
        def read_page(self, image):
            raise AssertionError("read_page must not run")

    engine = NoPage({(px(50) - px(10), px(20) - px(10)): ("Örnek", 0.95)})
    read_by_name(template(Section(1, (10.0, 10.0, 50.0, 20.0))), 1, blank, engine)


def test_missing_label_falls_through_to_the_next_section():
    engine = LabelEngine([w("Başka", 300, 400)], ("Kutu", 0.95))
    t = label_template("Şube", extra_sections=[Section(1, (10.0, 10.0, 50.0, 20.0))])
    value = read_by_name(t, 1, blank, engine)["Ünvan"]
    assert value.value == "Kutu" and value.section == 1
    assert value.readings[0].problem == "Etiket bulunamadı: Şube"
    assert value.readings[0].confidence == 0.0


def test_empty_region_is_reported_and_leading_debris_dropped():
    engine = LabelEngine([w("Şube", 300, 400)], ("", 0.0))
    value = read_by_name(label_template("Şube"), 1, blank, engine)["Ünvan"]
    assert value.flagged and value.readings[0].problem == "Etiketin yanında yazı yok."
    engine = LabelEngine([w("Şube", 300, 400)], (": - Örnek", 0.9))
    assert read_by_name(label_template("Şube"), 1, blank, engine)["Ünvan"].value == "Örnek"
    engine = LabelEngine([w("Şube", 300, 400)], (" : ", 0.9))
    value = read_by_name(label_template("Şube"), 1, blank, engine)["Ünvan"]
    assert value.readings[0].problem == "Etiketin yanında yazı yok."


def test_edits_and_repeats_lower_the_confidence():
    engine = LabelEngine([w("Şube", 300, 400)], ("Örnek", 1.0))
    t = label_template("Şubee")  # key of 5: one edit allowed, "Şube" is one off
    reading = read_by_name(t, 1, blank, engine)["Ünvan"].readings[0]
    assert reading.confidence == pytest.approx(0.9)
    engine = LabelEngine([w("Şube", 300, 400), w("Şube", 300, 900)], ("Örnek", 1.0))
    value = read_by_name(label_template("Şube"), 1, blank, engine)["Ünvan"]
    assert value.readings[0].confidence == pytest.approx(0.9)
    assert value.readings[0].problem == "Etiket birden çok yerde bulundu"
    assert value.value == "Örnek"  # still usable


def test_search_area_limits_the_label():
    engine = LabelEngine([w("Şube", 300, 400)])
    t = label_template("Şube", search=(150.0, 0.0, 210.0, 100.0))  # the word is at x=25 mm
    assert read_by_name(t, 1, blank, engine)["Ünvan"].flagged


def test_shapes_and_suffixes_apply_to_label_readings():
    t = label_template("Şube")
    t.add_suffix("Şubesi")
    t.set_strip_suffixes("Ünvan", True)
    engine = LabelEngine([w("Şube", 300, 400)], ("Örnek Şubesi", 0.95))
    assert read_by_name(t, 1, blank, engine)["Ünvan"].value == "Örnek"
    t.add_shape("Ünvan", "####")
    value = read_by_name(t, 1, blank, engine)["Ünvan"]
    assert value.flagged and value.readings[0].problem.startswith("Biçime uymuyor")


def test_shared_name_without_lists_is_not_found_not_a_crash(tmp_path):
    engine = LabelEngine([w("Şube", 300, 400)])
    t = label_template(shared="Ortak")
    value = read_by_name(t, 1, blank, engine)["Ünvan"]
    assert value.flagged and "Ortak" in value.readings[0].problem
    lists = LabelListStore(tmp_path)
    lists.create("Ortak", "", ["Şube"])
    assert read_document(t, 1, blank, engine, lists)[t.variables[0].key].value == "Örnek A.Ş."


def test_missing_shared_list_is_named_even_when_own_labels_are_read():
    engine = LabelEngine([w("Şube", 300, 400)])
    t = label_template("Şube", shared="Ortak")
    value = read_by_name(t, 1, blank, engine)["Ünvan"]
    assert value.value == "Örnek A.Ş."  # the own labels still read the value
    assert value.readings[0].problem == "Ortak etiket listesi yok: Ortak"
    t = label_template("Yok", shared="Ortak")  # not found: the missing list is the reason
    value = read_by_name(t, 1, blank, engine)["Ünvan"]
    assert value.flagged and value.readings[0].problem == "Ortak etiket listesi yok: Ortak"


def test_engine_without_words_is_not_found():
    engine = LabelEngine([])
    value = read_by_name(label_template("Şube"), 1, blank, engine)["Ünvan"]
    assert value.flagged and value.readings[0].problem == "Etiket bulunamadı: Şube"


@needs_tesseract
def test_one_label_section_reads_the_label_at_two_positions():
    from PIL import ImageDraw, ImageFont

    from evrakci.pipeline.ocr.synthetic import find_font
    from evrakci.pipeline.ocr.tesseract import TesseractEngine

    font = ImageFont.truetype(str(find_font()), 48)
    pages = []
    for x, y, value in ((250, 500, "Gebze Şubesi"), (700, 1700, "Darıca Şubesi")):
        img = Image.new("L", A4, 255)
        ImageDraw.Draw(img).text((x, y), f"Şube Ünvanı: {value}", fill=0, font=font)
        pages.append(img)
    t = label_template("Şube Ünvanı:")
    got = read_document(t, 1, lambda _i: pages[0], TesseractEngine())
    other = read_document(t, 1, lambda _i: pages[1], TesseractEngine())
    key = t.variables[0].key
    assert "Gebze" in got[key].value and "Darıca" in other[key].value


# -- small text the whole-page reading misses -----------------------------------------------------

from PIL import ImageDraw  # noqa: E402


class SmallTextEngine(LabelEngine):
    """The whole page reads garbled; a band read (any smaller image) finds the label in it."""

    def __init__(self, band_words, page_words=()):
        super().__init__(list(page_words), ("ÖRNEK A.Ş. ORHANGAZİ ŞUBESİ", 0.9))
        self.band_words = band_words
        self.band_calls = []

    def read_page(self, image):
        if image.size == A4:
            return super().read_page(image)
        self.band_calls.append(image.size)
        return list(self.band_words)


def small_line_page():
    """A page with one thin (2 mm) line of ink at y 900, x 120 to 2360."""
    img = Image.new("L", A4, 255)
    ImageDraw.Draw(img).rectangle((120, 900, 2360, 920), fill=0)
    return img


def test_label_missed_on_the_whole_page_is_found_in_its_text_band():
    page = small_line_page()
    # words in the band image's own pixels: the band starts at the line minus its padding
    engine = SmallTextEngine([Word("Firma", (10, 6, 60, 26), 0.9),
                              Word("Unvanı:", (64, 6, 130, 26), 0.9)],
                             page_words=[w("Frma", 120, 900, 50)])
    t = label_template("Firma Unvanı:")
    found = []
    values = read_document(t, 1, lambda _i: page, engine, on_label=found.append)
    value = values[t.variables[0].key]
    assert value.value == "ÖRNEK A.Ş. ORHANGAZİ ŞUBESİ" and not value.flagged
    assert engine.page_calls == 1 and len(engine.band_calls) == 1
    (finding,) = found
    assert finding.text == "Firma Unvanı:"
    label = finding.label
    assert 120 <= label[0] < 160 and 890 <= label[1] <= 905 and label[3] <= 930
    assert finding.region[0] > label[2]  # the value is read right of the label, on the page


def test_an_engine_that_reads_many_at_once_gets_every_band_once():
    class ManyEngine(SmallTextEngine):
        def read_blocks(self, images):
            self.band_calls.append(len(images))
            return [list(self.band_words) if i == 0 else [] for i in range(len(images))]

    page = small_line_page()
    for y in (1200, 1500):
        ImageDraw.Draw(page).rectangle((120, y, 2360, y + 20), fill=0)
    engine = ManyEngine([Word("Firma", (10, 6, 60, 26), 0.9),
                         Word("Unvanı:", (64, 6, 130, 26), 0.9)])
    t = label_template("Firma Unvanı:")  # found in the first band
    t.add_variable("Adres")  # found in none
    t.add_section("Adres", Section(1, (0.0, 0.0, 210.0, 297.0),
                                   anchor=Anchor(["Adres"], None, (1.0, -1.0, 80.0, 6.0))))
    values = read_document(t, 1, lambda _i: page, engine)
    assert values[t.variables[0].key].value == "ÖRNEK A.Ş. ORHANGAZİ ŞUBESİ"
    assert engine.band_calls == [3]


@pytest.mark.parametrize("size", [(2480, 3508), (2345, 3318), (2481, 3509), (3507, 2480)])
def test_tiles_cover_the_page_and_none_lies_in_another(size):
    from evrakci.pipeline.templates.locate import page_tiles

    tiles = page_tiles((0, 0, *size), size)
    assert len(tiles) == 16
    covered = Image.new("1", size)
    for tile in tiles:
        covered.paste(1, tile)
    assert covered.getextrema()[0] != 0


def test_band_reads_are_kept_for_every_section_of_the_page():
    engine = SmallTextEngine([Word("Başka", (10, 6, 60, 26), 0.9)])
    t = label_template("Firma Unvanı:")
    t.add_variable("Adres")
    t.add_section("Adres", Section(1, (0.0, 0.0, 210.0, 297.0),
                                   anchor=Anchor(["Adres"], None, (1.0, -1.0, 80.0, 6.0))))
    page = small_line_page()
    read_document(t, 1, lambda _i: page, engine)
    assert len(engine.band_calls) == 1  # the band was read once, not once per section


def test_label_found_on_the_whole_page_reads_no_band():
    engine = SmallTextEngine([], page_words=[w("Şube", 120, 900, 120)])
    page = small_line_page()
    read_by_name(label_template("Şube"), 1, lambda _i: page, engine)
    assert engine.band_calls == []


def test_normal_sized_lines_are_not_read_again():
    img = Image.new("L", A4, 255)
    ImageDraw.Draw(img).rectangle((120, 900, 2360, 960), fill=0)  # 5 mm tall: normal text
    engine = SmallTextEngine([Word("Şube", (10, 6, 60, 26), 0.9)])
    value = read_by_name(label_template("Şube"), 1, lambda _i: img, engine)["Ünvan"]
    assert engine.band_calls == [] and value.flagged


def unsure(text, x, y, width=200):
    return Word(text, (x, y, x + width, y + 40), 0.3)


def test_poorly_read_page_is_read_again_in_tiles():
    # a faint printout of a screen: the page reading is mostly unsure, the label is missing
    img = Image.new("L", A4, 255)
    ImageDraw.Draw(img).rectangle((120, 900, 2360, 960), fill=0)  # normal text: no band
    engine = SmallTextEngine([Word("Firma", (120, 900, 200, 940), 0.9),
                              Word("Unvanı:", (210, 900, 330, 940), 0.9)],
                             page_words=[unsure("Frma", 120, 900), unsure("xx", 400, 1500)])
    found = []
    t = label_template("Firma Unvanı:")
    value = read_document(t, 1, lambda _i: img, engine,
                          on_label=found.append)[t.variables[0].key]
    assert engine.band_calls and not value.flagged
    (finding,) = found
    assert finding.label[0] == 120 and finding.label[1] == 900  # in page pixels


def test_well_read_page_is_not_read_in_tiles():
    img = Image.new("L", A4, 255)
    ImageDraw.Draw(img).rectangle((120, 900, 2360, 960), fill=0)
    engine = SmallTextEngine([Word("Şube", (120, 900, 200, 940), 0.9)],
                             page_words=[w("Sözleşme", 120, 900), w("madde", 400, 1500)])
    value = read_by_name(label_template("Şube"), 1, lambda _i: img, engine)["Ünvan"]
    assert engine.band_calls == [] and value.flagged


@needs_tesseract
def test_real_tesseract_finds_a_small_condensed_label():
    from PIL import ImageFilter, ImageFont

    from evrakci.pipeline.ocr.synthetic import find_font
    from evrakci.pipeline.ocr.tesseract import TesseractEngine

    text = ("Firma Unvanı: ÖRNEK GIDA TEKSTİL İNŞAAT TURİZM NAKLİYAT OTOMOTİV ENERJİ "
            "SANAYİ VE TİCARET ANONİM ŞİRKETİ ORHANGAZİ ŞUBESİ")
    font = ImageFont.truetype(str(find_font()), 60)
    probe = Image.new("L", (8000, 120), 255)
    draw = ImageDraw.Draw(probe)
    box = draw.textbbox((0, 0), text, font=font)
    draw.text((0, 0), text, fill=0, font=font)
    # squeezed to 14 px high across nearly the whole page width, as on a real tax plate.
    # Not smaller: how a line at the edge of legibility reads depends on the Tesseract build
    # and font (CI Linux, Windows Arial), so this checks the end result, not the page miss.
    line = probe.crop((0, box[1], box[2], box[3])).resize((2240, 14), Image.LANCZOS)
    page = Image.new("L", A4, 255)
    page.paste(line, (120, 900))
    big = ImageFont.truetype(str(find_font()), 48)
    ImageDraw.Draw(page).text((200, 300), "VERGİ LEVHASI", fill=0, font=big)
    ImageDraw.Draw(page).text((200, 1200), "Vergi Dairesi: Gebze", fill=0, font=big)
    page = page.filter(ImageFilter.GaussianBlur(0.7))
    engine = TesseractEngine()
    found = []
    t = label_template("Firma Unvanı:")
    values = read_document(t, 1, lambda _i: page, engine, on_label=found.append)
    assert found and 110 <= found[0].label[0] <= 140 and 890 <= found[0].label[1] <= 920
    assert values[t.variables[0].key].readings[0].problem != "Etiket bulunamadı: Firma Unvanı:"


@needs_tesseract
@pytest.mark.parametrize("clip", [0.1, 0.2])
def test_a_tight_box_that_clips_its_letters_still_reads_the_value(clip):
    """Drawn closely around a value, a box often cuts the tops, bottoms and ends of its
    letters; the read takes a little room around it (owner report, 2026-12-18)."""
    from PIL import ImageFont

    from evrakci.pipeline.ocr.synthetic import find_font
    from evrakci.pipeline.ocr.tesseract import TesseractEngine
    from evrakci.pipeline.templates.model import Section, Template

    font = ImageFont.truetype(str(find_font()), 42)
    page = Image.new("L", A4, 255)
    draw = ImageDraw.Draw(page)
    lines = ["Şirketin merkezi ve şubeleri", "GEBZE VERGİ DAİRESİ", "Kayıt tarihi ve sayısı"]
    for i, text in enumerate(lines):
        draw.text((300, 900 + 52 * i), text, fill=0, font=font)
    x0, y0, x1, y1 = draw.textbbox((300, 952), lines[1], font=font)
    cut = clip * (y1 - y0)
    to_mm = 25.4 / 300
    box = tuple(v * to_mm for v in (x0 + cut, y0 + cut, x1 - cut, y1 - cut))
    t = Template(id="t", name="T")
    t.add_variable("Daire")
    t.add_section("Daire", Section(1, box))
    value = read_document(t, 1, lambda _i: page, TesseractEngine())[t.variables[0].key]
    assert value.value == "GEBZE VERGİ DAİRESİ" and not value.flagged


COMBINED = "Mersis Numarası/Ticaret Sicil No"
MERSIS_LABELS = [COMBINED, COMBINED + ":", "MERSİS NUMARASI", "Mersis Numarası", "Mersis No"]
SICIL_LABELS = [COMBINED, COMBINED + ":", "Sicil No", "Ticaret Sicil No"]


def _combined_template():
    t = Template(id="t", name="T")
    for name, labels in (("Mersis No", MERSIS_LABELS), ("Ticaret Sicil No", SICIL_LABELS)):
        t.add_variable(name)
        t.add_section(name, Section(1, (0.0, 0.0, 210.0, 297.0),
                                    anchor=Anchor(labels, None, (1.0, -1.0, 80.0, 6.0))))
    return t


def test_a_combined_label_gives_each_variable_its_own_part_of_the_value():
    words = [w("Mersis", 300, 400, 120), w("Numarası/Ticaret", 430, 400, 300),
             w("Sicil", 740, 400, 100), w("No", 850, 400, 60)]
    engine = LabelEngine(words, ("012345678901234 / 0345", 0.9))
    values = read_by_name(_combined_template(), 1, blank, engine)
    assert values["Mersis No"].value == "012345678901234"
    assert values["Ticaret Sicil No"].value == "0345"


def test_a_value_after_a_plain_label_keeps_its_slash():
    t = label_template("Ticaret Sicil No")
    engine = LabelEngine([w("Ticaret", 300, 400, 150), w("Sicil", 460, 400, 100),
                          w("No", 570, 400, 60)], ("1234/56", 0.9))
    assert read_by_name(t, 1, blank, engine)["Ünvan"].value == "1234/56"


@needs_tesseract
def test_real_tesseract_splits_a_combined_label_on_a_generated_page():
    from PIL import ImageFont

    from evrakci.pipeline.ocr.synthetic import find_font
    from evrakci.pipeline.ocr.tesseract import TesseractEngine

    font = ImageFont.truetype(str(find_font()), 40)
    page = Image.new("L", A4, 255)
    draw = ImageDraw.Draw(page)
    draw.text((200, 300), "ÖRNEK BELGE", fill=0, font=font)
    draw.text((200, 600), "Mersis Numarası/Ticaret Sicil No: 0123456789012345/0345",
              fill=0, font=font)
    draw.text((200, 900), "Adres: Örnek Mahallesi No 5", fill=0, font=font)
    values = read_by_name(_combined_template(), 1, lambda _i: page, TesseractEngine())
    # the split is checked on the text read; Tesseract's confidence on a long run of
    # digits jumps between builds and scales, so whether it clears 0.70 is not tested here
    assert values["Mersis No"].readings[0].text == "0123456789012345"
    assert values["Ticaret Sicil No"].readings[0].text == "0345"


@pytest.mark.parametrize("read", [": Örnek A.Ş.", "Örnek A.Ş. :", ": Örnek A.Ş.:"])
def test_stray_colons_around_a_value_are_dropped(read):
    engine = LabelEngine([w("Unvan", 300, 400, 150), w(":", 460, 400, 20)], (read, 0.9))
    t = label_template("Şube Unvanı", "Unvan")
    assert read_by_name(t, 1, blank, engine)["Ünvan"].value == "Örnek A.Ş."


def test_colons_in_a_combined_value_are_dropped_from_each_part():
    words = [w("Mersis", 300, 400, 120), w("Numarası/Ticaret", 430, 400, 300),
             w("Sicil", 740, 400, 100), w("No:", 850, 400, 60)]
    engine = LabelEngine(words, (": 012345678901234 : / 0345:", 0.9))
    values = read_by_name(_combined_template(), 1, blank, engine)
    assert values["Mersis No"].value == "012345678901234"
    assert values["Ticaret Sicil No"].value == "0345"


def test_an_eski_unvan_line_is_not_read_as_the_plain_unvan():
    """"Unvan" is within reach of "Unvanı" on the Eski line; that line belongs to the
    variable labelled "Eski Ticaret Unvanı", so Ünvan reads the Yeni line."""
    t = Template(id="t", name="T")
    for name, labels in (("Ünvan", ["Unvan", "Yeni Ticaret Unvanı"]),
                         ("Eski Ünvan", ["Eski Ticaret Unvanı"])):
        t.add_variable(name)
        t.add_section(name, Section(1, (0.0, 0.0, 210.0, 297.0),
                                    anchor=Anchor(labels, None, (1.0, -1.0, 80.0, 6.0))))
    words = [w("Eski", 300, 400, 80), w("Ticaret", 390, 400, 150), w("Unvanı", 550, 400, 130),
             w("Yeni", 300, 600, 80), w("Ticaret", 390, 600, 150), w("Unvanı", 550, 600, 130)]
    found = []
    read_document(t, 1, blank, LabelEngine(words), on_label=found.append)
    names = t.names_by_key()
    assert {names[f.key]: f.label[1] for f in found} == {"Ünvan": 600, "Eski Ünvan": 400}


@pytest.mark.parametrize("read", ["| 0123456789012345", "0123456789012345 —-",
                                  "_0123456789012345_", "! 0123456789012345"])
def test_table_borders_and_underline_ends_are_dropped_around_a_value(read):
    engine = LabelEngine([w("Mersis", 300, 400, 150), w("No", 460, 400, 60)], (read, 0.9))
    t = label_template("Mersis No")
    assert read_by_name(t, 1, blank, engine)["Ünvan"].value == "0123456789012345"


def test_a_value_ends_before_the_next_label_on_its_line():
    """A table row holds two fields: "MERSİS NUMARASI 0123… TİCARET SİCİL NO 7788"."""
    t = Template(id="t", name="T")
    for name, labels in (("Mersis No", ["MERSİS NUMARASI"]), ("Sicil No", ["TİCARET SİCİL NO"])):
        t.add_variable(name)
        t.add_section(name, Section(1, (0.0, 0.0, 210.0, 297.0),
                                    anchor=Anchor(labels, None, (1.0, -1.0, 150.0, 6.0))))
    words = [w("MERSİS", 100, 400, 140), w("NUMARASI", 250, 400, 200),
             w("TİCARET", 1200, 400, 160), w("SİCİL", 1370, 400, 110), w("NO", 1490, 400, 50)]
    engine = LabelEngine(words)
    read_document(t, 1, blank, engine)
    mersis_width = engine.regions[0][0]
    assert 450 + mersis_width < 1200
