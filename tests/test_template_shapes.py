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
