import pytest
from PIL import Image, ImageDraw

from evrakci.pipeline.ocr.engine import Word
from evrakci.pipeline.templates.locate import (
    QUICK_BELOW,
    QUICK_RIGHT,
    LabelMatch,
    find_label,
    strip_region,
    text_lines,
    value_region,
)
from evrakci.pipeline.templates.model import Anchor

DPI = 300
MM = DPI / 25.4
H = 40  # word height in pixels


def word(text, x, y, w=None):
    w = w or 20 * len(text)
    return Word(text, (x, y, x + w, y + H), 0.9)


def row(texts, x, y):
    """Words side by side on one line."""
    out = []
    for text in texts.split():
        w = word(text, x, y)
        out.append(w)
        x = w.box[2] + 15
    return out


def lines(*rows):
    return text_lines([w for r in rows for w in r])


def test_lines_group_by_height_and_sort():
    ls = lines(row("b c", 300, 100), row("a", 50, 104), row("z", 50, 400))
    assert [[w.text for w in line.words] for line in ls] == [["a", "b", "c"], ["z"]]


def test_reading_order_beats_a_longer_variant_lower_on_the_page():
    """The trial's footer: the real label is high, a footer sentence contains a longer variant."""
    ls = lines(row("Ünvanı: Yıldız Tekstil", 100, 300),
               row("Ticaret ünvanı değişikliği halinde odaya bildirilir", 100, 3000))
    match = find_label(ls, ["Ticaret Ünvanı", "Ünvanı"])
    assert match.box[1] == 300 and match.box[0] == 100
    assert match.count == 2


def test_a_longer_variant_wins_at_the_same_spot():
    ls = lines(row("Ticaret Ünvanı: X", 100, 300))
    match = find_label(ls, ["Ünvanı", "Ticaret Ünvanı"])
    assert match.box[0] == 100 and match.count == 1  # the two phrases are one place


def test_same_line_leftmost_wins():
    ls = lines(row("Adı", 800, 300), row("Adı", 100, 302))
    assert find_label(ls, ["Adı"]).box[0] == 100


def test_case_punctuation_and_edits():
    for text in ("UNVANI", "Ünvanı:", "ünvanı", "Ünvani"):
        assert find_label(lines(row(text, 100, 100)), ["Ünvanı"]) is not None, text
    exact = find_label(lines(row("Ünvanı:", 100, 100)), ["Ünvanı"])
    assert exact.edits == 0
    assert find_label(lines(row("Ünvani", 100, 100)), ["Ünvanı"]).edits == 1


def test_two_edits_off_a_six_letter_label_do_not_match():
    assert find_label(lines(row("Unvani", 100, 100)), ["Ünvanı"]) is None  # U/Ü and i/ı
    assert find_label(lines(row("Ünyoni", 100, 100)), ["Ünvanı"]) is None


def test_a_long_label_allows_more_edits():
    label = "Ticaret Sicil Numarası"  # 20 letters: 3 edits
    assert find_label(lines(row("Ticaret Sicil Numarasi", 100, 100)), [label]).edits == 1
    assert find_label(lines(row("Ticaret Sicll Nunarasi", 100, 100)), [label]).edits == 3
    assert find_label(lines(row("Tjcaret Sicll Nunarasl", 100, 100)), [label]) is None


def test_multi_word_label_and_no_match():
    ls = lines(row("İŞYERİ ADRESİ Atatürk Cad.", 100, 100))
    assert find_label(ls, ["İşyeri Adresi"]).box == (100, 100, ls[0].words[1].box[2], 100 + H)
    assert find_label(ls, ["Telefon"]) is None
    assert find_label(ls, []) is None


def test_search_area_limits_the_words():
    ls = lines(row("Ünvanı", 100, 100), row("Ünvanı", 100, 2000))
    low = find_label(ls, ["Ünvanı"], (0, 1000, 2480, 3000))
    assert low.box[1] == 2000
    assert find_label(ls, ["Ünvanı"], (0, 1000, 50, 3000)) is None


def test_count_counts_distinct_places():
    ls = lines(row("Ünvanı", 100, 100), row("Ünvanı", 100, 600), row("Ünvanı", 900, 600))
    assert find_label(ls, ["Ünvanı", "Ünvanı:"]).count == 3


def test_quick_fills():
    assert QUICK_RIGHT(4.0, 150.0) == (1.0, -1.0, 150.0, 5.0)
    assert QUICK_RIGHT(4.0, 0.5) == (1.0, -1.0, 2.0, 5.0)  # never an empty range
    assert QUICK_BELOW(4.0, 22.0, 150.0) == (-22.0, 4.0, 150.0, 16.0)


def match_at(box):
    return LabelMatch(box, 0, 1)


def anchor(range_mm, **kw):
    return Anchor(["A"], None, range_mm, **kw)


def test_value_region_follows_the_range_and_is_clipped():
    m = match_at((300, 400, 600, 440))
    region = value_region(m, anchor((10.0, -1.0, 50.0, 6.0)), (2480, 3508))
    assert region == (600 + round(10 / 25.4 * DPI), 400 - round(1 / 25.4 * DPI),
                      600 + round(50 / 25.4 * DPI), 400 + round(6 / 25.4 * DPI))
    clipped = value_region(m, anchor((10.0, -100.0, 500.0, 6.0)), (1000, 3508))
    assert clipped[1] == 0 and clipped[2] == 1000
    assert value_region(m, anchor((300.0, 0.0, 400.0, 6.0)), (1000, 3508)) is None


def test_below_range_starts_left_of_the_label():
    m = match_at((300, 400, 600, 440))
    left = round(22 / 25.4 * DPI)
    region = value_region(m, anchor((-22.0, 4.0, 100.0, 16.0)), (2480, 3508))
    assert region[0] == 600 - left and region[1] == 400 + round(4 / 25.4 * DPI)


def page(w=2480, h=3508):
    img = Image.new("L", (w, h), 255)
    return img, ImageDraw.Draw(img)


def test_right_hand_range_stops_at_the_first_8_mm_gap():
    img, d = page()
    d.rectangle((650, 410, 900, 430), fill=0)  # the value
    d.rectangle((1000, 410, 1200, 430), fill=0)  # 100 px = 8.5 mm away: a second column
    m = match_at((300, 400, 600, 440))
    region = value_region(m, anchor((1.0, -1.0, 80.0, 6.0)), img.size, DPI, img)
    assert region[2] == 901
    # a 6 mm gap (71 px) does not stop it
    img2, d2 = page()
    d2.rectangle((650, 410, 900, 430), fill=0)
    d2.rectangle((970, 410, 1200, 430), fill=0)
    region2 = value_region(m, anchor((1.0, -1.0, 80.0, 6.0)), img2.size, DPI, img2)
    assert region2[2] > 1200
    # a smaller gap_mm stops it
    region3 = value_region(m, anchor((1.0, -1.0, 80.0, 6.0), gap_mm=5.0), img2.size, DPI, img2)
    assert region3[2] <= 901


def test_gap_rule_does_not_apply_below_and_ink_is_needed_first():
    img, d = page()
    d.rectangle((300, 500, 400, 520), fill=0)
    d.rectangle((900, 500, 1000, 520), fill=0)
    m = match_at((300, 400, 600, 440))
    below = value_region(m, anchor((-22.0, 4.0, 100.0, 16.0)), img.size, DPI, img)
    assert below[2] == 600 + round(100 / 25.4 * DPI)
    blank = value_region(m, anchor((1.0, -1.0, 80.0, 6.0)), img.size, DPI, img)  # no image
    assert blank[2] == 600 + round(80 / 25.4 * DPI)
    empty, _ = page()
    nothing = value_region(m, anchor((1.0, -1.0, 80.0, 6.0)), empty.size, DPI, empty)
    assert nothing == blank


def test_strip_height_follows_the_measured_line():
    img, d = page()
    d.rectangle((300, 400, 600, 440), fill=0)  # label
    d.rectangle((650, 412, 1100, 436), fill=0)  # value line, 24 px tall
    m = match_at((300, 400, 600, 440))
    region = value_region(m, anchor((1.0, -1.0, 80.0, 6.0)), img.size)
    box = strip_region(img, m, region, round(8 / 25.4 * DPI))
    assert box[1] == 412 - 2 and box[3] == 436 + 1 + 2
    assert box[0] == region[0] and 1100 <= box[2] <= 1105


def test_strip_stops_at_the_gap_and_at_the_range_end():
    img, d = page()
    d.rectangle((650, 412, 900, 436), fill=0)
    d.rectangle((1100, 412, 1300, 436), fill=0)  # past an 8 mm gap
    m = match_at((300, 400, 600, 440))
    region = value_region(m, anchor((1.0, -1.0, 80.0, 6.0)), img.size)
    assert strip_region(img, m, region, 95)[2] <= 905
    far = value_region(m, anchor((1.0, -1.0, 20.0, 6.0)), img.size)
    assert far[2] < 900 and strip_region(img, m, far, 95)[2] == far[2]


def test_strip_on_a_blank_line_keeps_the_band():
    img, _ = page()
    m = match_at((300, 400, 600, 440))
    region = value_region(m, anchor((1.0, -1.0, 80.0, 6.0)), img.size)
    box = strip_region(img, m, region, 95)
    assert box[0] == region[0] and box[2] == region[2] and box[1] < 400 < 440 < box[3]


@pytest.mark.parametrize("text", ["Ünvanı", "ÜNVANI:"])
def test_match_box_is_the_phrase_box(text):
    ls = lines(row(text, 120, 250))
    assert find_label(ls, ["Ünvanı"]).box[:2] == (120, 250)


def test_punctuation_only_word_never_matches_a_label():
    lines = text_lines([word(":", 100, 100, 20), word("-", 200, 100, 20)])
    assert find_label(lines, ["a", "ab"]) is None
    assert find_label(lines, [":"]) is None


def test_strip_ignores_a_stray_line_separated_by_blank_rows():
    img, d = page()
    d.rectangle((300, 400, 600, 440), fill=0)  # label
    d.rectangle((650, 412, 1100, 436), fill=0)  # the value line
    d.rectangle((650, 443, 1100, 445), fill=0)  # stray ink inside the widened band (label +-6 px)
    m = match_at((300, 400, 600, 440))
    region = value_region(m, anchor((1.0, -1.0, 80.0, 6.0)), img.size)
    box = strip_region(img, m, region, round(8 / 25.4 * DPI))
    assert box[3] == 436 + 1 + 2 and box[1] == 412 - 2


def test_quick_range_uses_the_measured_label_or_the_assumed_one():
    from evrakci.pipeline.templates.locate import quick_range

    search = (20.0, 30.0, 80.0, 40.0)
    assert quick_range("right", search) == (1.0, -1.0, 38.0, 5.0)  # 4 mm line, 22 mm label
    assert quick_range("below", search) == (-22.0, 4.0, 38.0, 16.0)  # 22 mm label assumed
    label = (300, 380, 520, 440)  # measured: 220 x 60 px at 300 dpi
    right = quick_range("right", search, label, 300)
    assert right[:2] == (1.0, -1.0) and right[3] == 6.08
    assert right[2] == pytest.approx(80.0 - 520 / 300 * 25.4, abs=0.01)  # to the area's edge
    below = quick_range("below", search, label, 300)
    assert below[:2] == (-18.63, 5.08) and below[3] == 17.08
    assert below[2] == pytest.approx(80.0 - 520 / 300 * 25.4, abs=0.01)
    with pytest.raises(ValueError):
        quick_range("left", search)


def test_whole_page_saginda_reaches_past_80_mm():
    from evrakci.pipeline.templates.locate import quick_range

    label = (120, 900, 400, 930)  # "Firma Unvanı:" near the left edge of an A4 page
    right = quick_range("right", (0.0, 0.0, 210.0, 297.0), label, 300)
    assert right[2] == pytest.approx(210.0 - 400 / 300 * 25.4, abs=0.01) and right[2] > 170


def test_small_text_bands_keep_only_small_lines_cut_to_their_ink():
    from PIL import ImageDraw

    from evrakci.pipeline.templates.locate import small_text_bands

    img = Image.new("L", (2480, 3508), 255)
    d = ImageDraw.Draw(img)
    d.rectangle((120, 900, 2360, 920), fill=0)  # small line (21 px, under 3.5 mm)
    d.rectangle((300, 896, 310, 897), fill=0)  # an accent 2 px above it: the same line
    d.rectangle((200, 1200, 900, 1260), fill=0)  # normal text (61 px): left to page OCR
    d.rectangle((100, 1500, 2000, 1501), fill=0)  # a rule: not text
    bands = small_text_bands(img, (0, 0, 2480, 3508))
    assert bands == [(114, 890, 2367, 927)]
    assert small_text_bands(img, (0, 1000, 2480, 3508)) == []  # outside the area
    inside = small_text_bands(img, (500, 0, 1000, 3508))
    assert inside == [(500, 894, 1000, 927)]  # clipped to the area (the accent is outside)


def test_a_colon_after_the_label_does_not_end_the_value_at_the_gap_behind_it():
    img, d = page()
    d.rectangle((640, 414, 650, 426), fill=0)  # ":" just after the label
    d.rectangle((800, 410, 1100, 430), fill=0)  # the value, 150 px (12.7 mm) further on
    m = match_at((300, 400, 600, 440))
    region = value_region(m, anchor((1.0, -1.0, 80.0, 6.0)), img.size, DPI, img)
    assert region[2] > 1100
    box = strip_region(img, m, region, round(8 / 25.4 * DPI))
    assert box[2] > 1100


def test_an_exact_label_beats_a_header_a_few_letters_off_it_higher_up():
    """A form's header "Ticaret Sicili Müdürlüğü" is two edits from "Ticaret Sicil No"."""
    ls = lines(row("Ticaret Sicili Müdürlüğü", 100, 100),
               row("Ticaret Sicil No : 4711", 100, 900))
    match = find_label(ls, ["Ticaret Sicil No", "Sicil No"])
    assert match.box[1] == 900 and match.edits == 0


def test_a_value_wrapping_onto_lines_below_is_read_to_its_last_line():
    img, d = page()
    m = match_at((300, 400, 600, 440))
    for y in (405, 455, 505):  # three value lines, nothing in the label column beside them
        d.rectangle((650, y, 1500, y + 30), fill=0)
    d.rectangle((300, 600, 600, 630), fill=0)  # the next label, after a blank line
    d.rectangle((650, 600, 900, 630), fill=0)
    region = value_region(m, anchor((1.0, -1.0, 100.0, 4.0)), img.size, DPI, img)
    assert 535 <= region[3] < 600


def test_a_value_does_not_run_into_the_next_labels_line():
    img, d = page()
    m = match_at((300, 400, 600, 440))
    d.rectangle((650, 405, 1500, 435), fill=0)
    d.rectangle((300, 455, 600, 485), fill=0)  # the next label right below
    d.rectangle((650, 455, 900, 485), fill=0)
    d.rectangle((1700, 300, 1703, 1200), fill=0)  # a scanner streak down the page
    region = value_region(m, anchor((1.0, -1.0, 100.0, 4.0)), img.size, DPI, img)
    assert region[3] == 400 + round(4 / 25.4 * DPI)


def test_an_underline_or_a_streak_does_not_bridge_the_gap_to_the_next_column():
    img, d = page()
    m = match_at((300, 400, 600, 440))
    d.rectangle((300, 441, 640, 443), fill=0)  # the label's underline, out to the colon
    d.rectangle((650, 410, 900, 430), fill=0)  # the value
    d.rectangle((960, 300, 963, 900), fill=0)  # a scanner streak in the 11 mm gap
    d.rectangle((1030, 410, 1400, 430), fill=0)  # a second column
    region = value_region(m, anchor((1.0, -1.0, 100.0, 6.0)), img.size, DPI, img)
    assert region[2] < 960


def test_bounded_distance_is_exact_within_its_limit():
    import random

    from evrakci.pipeline.templates.keys import bounded_distance, distance

    rng = random.Random(7)
    for _ in range(2000):
        a = "".join(rng.choice("ABCÇ12") for _ in range(rng.randint(0, 9)))
        b = "".join(rng.choice("ABCÇ12") for _ in range(rng.randint(0, 9)))
        limit = rng.randint(0, 4)
        exact = distance(a, b)
        assert bounded_distance(a, b, limit) == (exact if exact <= limit else limit + 1)


def test_a_heading_is_not_a_label_that_ends_in_a_short_word():
    """"Ticaret Sicili" is two letters off "Ticaret Sicil No", but its "No" is not there."""
    labels = ["Sicil No", "Ticaret Sicil No", "Ticaret Sicil No:"]
    heading = row("ÖRNEKKÖY TİCARET SİCİLİ MEMURLUĞU", 100, 100)
    assert find_label(lines(heading), labels) is None
    match = find_label(lines(heading, row("Ticaret Sicili No : 4711", 100, 300)), labels)
    assert match.box[1] == 300 and match.count == 1
    assert find_label(lines(row("Ticaret Sicil N0 4711", 100, 300)), labels) is not None
