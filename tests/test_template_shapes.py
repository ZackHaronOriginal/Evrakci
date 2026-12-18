import pytest

from evrakci.pipeline.templates.model import (
    Template,
    TemplateError,
    template_from_dict,
    template_revision,
    template_to_dict,
)
from evrakci.pipeline.templates.shapes import compile_shape, matches, shape_suggestion


@pytest.mark.parametrize("value", ["123", "1234", " 123 "])
def test_digit_masks_accept(value):
    assert matches(value, ["###", "####"])


@pytest.mark.parametrize("value", ["12", "12345", "12a", ""])
def test_digit_masks_reject(value):
    assert not matches(value, ["###", "####"])


@pytest.mark.parametrize("value", ["Gemlik/300", "Orhangazi/3000", " Gemlik/300 ", "GEMLİK/1"])
def test_letters_slash_digits_accept(value):
    assert matches(value, ["@+/#+"])


@pytest.mark.parametrize("value", ["Gemlik/", "/300", "Gemlik300", "Gem lik/3"])
def test_letters_slash_digits_reject(value):
    assert not matches(value, ["@+/#+"])


def test_turkish_letters_are_letters():
    for letter in "çğıİöşüÇĞÖŞÜ":
        assert matches(letter, ["@"])
    assert not matches("5", ["@"])


def test_no_shapes_accepts_everything():
    assert matches("anything", [])
    assert shape_suggestion("12O4", []) is None


@pytest.mark.parametrize("mask", ["", "   ", "+#", "#++", "@ +"])
def test_invalid_masks_raise(mask):
    with pytest.raises(TemplateError):
        compile_shape(mask)


def test_suggestion_digit_ward():
    assert shape_suggestion("12O4", ["####"]) == "1204"
    assert shape_suggestion("l23", ["###"]) == "123"


def test_suggestion_letter_ward():
    assert shape_suggestion("Gem1ik/300", ["@+/#+"]) == "Gemlik/300"
    assert shape_suggestion("GEM1K/300", ["@+/#+"]) == "GEMIK/300"


def test_no_suggestion_when_matching_or_ambiguous_or_hopeless():
    assert shape_suggestion("1234", ["####"]) is None
    assert shape_suggestion("OO", ["###"]) is None  # needs two substitutions
    assert shape_suggestion("1O", ["##", "@@"]) is None  # two different fixes work
    assert shape_suggestion("abc", ["###"]) is None


def test_model_add_remove_and_serialise():
    t = Template(id="t", name="T")
    t.add_variable("No")
    assert "shapes" not in template_to_dict(t)["variables"][0]
    revision = template_revision(t)
    t.add_shape("No", " ### ")
    t.add_shape("No", "####")
    assert t.variable("No").shapes == ["###", "####"]
    assert template_revision(t) == revision
    assert template_from_dict(template_to_dict(t)).variable("No").shapes == ["###", "####"]
    with pytest.raises(TemplateError, match="zaten"):
        t.add_shape("No", "###")
    with pytest.raises(TemplateError):
        t.add_shape("No", "+")
    with pytest.raises(TemplateError):
        t.add_shape("Yok", "#")
    t.remove_shape("No", 0)
    assert t.variable("No").shapes == ["####"]
    with pytest.raises(TemplateError):
        t.remove_shape("No", 5)


# -- ranges, any text and the shape builder ----------------------------------------------------

from evrakci.pipeline.templates.shapes import DATE, NUMBER, TEXT, build_shape  # noqa: E402


@pytest.mark.parametrize(("mask", "good", "bad"), [
    ("#{3-4}", ["123", "4711"], ["12", "12345", "12a"]),
    ("#{16}", ["0123456789012345"], ["012345678901234", "01234567890123456"]),
    ("#{3-}", ["123", "123456789"], ["12"]),
    ("@{2-3}", ["AB", "ÇĞİ"], ["A", "ABCD", "A1"]),
    ("*{3-10}", ["Örnek A.Ş.", "a b"], ["ab", "Örnek Ticaret A.Ş."]),
    ("*+", ["anything at all 1/2"], [""]),
    ("*", ["a"], ["ab"]),
])
def test_ranges_and_any_text(mask, good, bad):
    for value in good:
        assert matches(value, [mask]), value
    for value in bad:
        assert not matches(value, [mask]), value


@pytest.mark.parametrize("mask", ["{3}", "#{}", "#{4-3}", "#{a}", "#{3", "#{0}", "#+{3}",
                                  "#{1000}", "#{1-99999999999}", "*+ *+", "*{2-} *+"])
def test_invalid_ranges_raise(mask):
    with pytest.raises(TemplateError):
        compile_shape(mask)


@pytest.mark.parametrize(("kind", "least", "most", "mask"), [
    (NUMBER, 16, 16, "#{16}"),
    (NUMBER, 3, 4, "#{3-4}"),
    (NUMBER, 3, None, "#{3-}"),
    (NUMBER, None, None, "#+"),
    (TEXT, None, None, "*+"),
    (TEXT, 5, 120, "*{5-120}"),
    (DATE, None, None, "##.##.####"),
])
def test_build_shape(kind, least, most, mask):
    assert build_shape(kind, least, most) == mask
    compile_shape(mask)


def test_suggestion_works_with_ranges():
    assert shape_suggestion("47I1", ["#{3-4}"]) == "4711"


def test_compare_chars_is_set_checked_and_saved():
    t = Template(id="t", name="T")
    t.add_variable("Mersis No")
    assert t.variable("Mersis No").compare_chars == 0
    t.set_compare_chars("Mersis No", 11)
    assert template_from_dict(template_to_dict(t)).variable("Mersis No").compare_chars == 11
    for bad in (-1, 1000):
        with pytest.raises(TemplateError):
            t.set_compare_chars("Mersis No", bad)
    t.set_compare_chars("Mersis No", 0)
    assert "compare_chars" not in template_to_dict(t)["variables"][0]
