import pytest
from test_template_read import SizeEngine, blank, px, read_by_name

from evrakci.pipeline.naming import build_name
from evrakci.pipeline.templates.model import (
    Section,
    Template,
    TemplateError,
    template_from_dict,
    template_revision,
    template_to_dict,
)
from evrakci.pipeline.templates.values import strip_suffix


@pytest.mark.parametrize(("value", "suffixes", "expected"), [
    ("Gemlik Tekstil ŞUBESİ", ["şubesi"], "Gemlik Tekstil"),
    ("Gemlik Tekstil şubesi", ["ŞUBESİ"], "Gemlik Tekstil"),
    ("Gemlik ŞUBESİ Tekstil", ["şubesi"], "Gemlik ŞUBESİ Tekstil"),  # middle kept
    ("Gemlik Tekstil ŞUBESİ.", ["ŞUBESİ"], "Gemlik Tekstil"),
    ("Gemlik Tekstil - ŞUBESİ ;", ["ŞUBESİ"], "Gemlik Tekstil"),
    ("Gemlik Merkez Şubesi", ["Şubesi", "Merkez Şubesi"], "Gemlik"),  # longest first
    ("Gemlik Merkezi Şubesi", ["Şubesi", "Merkezi"], "Gemlik Merkezi"),  # once only
    ("ŞUBESİ", ["ŞUBESİ"], "ŞUBESİ"),  # never the whole value
    ("Gemlik", [], "Gemlik"),
    ("Gemlik", ["  ", ""], "Gemlik"),
])
def test_strip_suffix(value, suffixes, expected):
    assert strip_suffix(value, suffixes) == expected


def test_model_add_remove_and_errors():
    t = Template(id="t", name="T")
    t.add_variable("Ünvan")
    t.add_suffix(" ŞUBESİ ")
    assert t.strip_suffixes == ["ŞUBESİ"]
    with pytest.raises(TemplateError, match="zaten"):
        t.add_suffix("şubesi")
    with pytest.raises(TemplateError, match="boş"):
        t.add_suffix("  ")
    with pytest.raises(TemplateError):
        t.remove_suffix(3)
    t.set_strip_suffixes("Ünvan", True)
    again = template_from_dict(template_to_dict(t))
    assert again.strip_suffixes == ["ŞUBESİ"]
    assert again.variable("Ünvan").strip_suffixes is True
    with pytest.raises(TemplateError):
        t.set_strip_suffixes("Yok", True)
    t.remove_suffix(0)
    assert t.strip_suffixes == []


def test_default_template_serialises_without_suffix_keys():
    t = Template(id="t", name="T")
    t.add_variable("Ünvan")
    data = template_to_dict(t)
    assert "strip_suffixes" not in data
    assert "strip_suffixes" not in data["variables"][0]


def test_revision_follows_list_and_flag_but_not_unused():
    t = Template(id="t", name="T")
    t.add_variable("Ünvan")
    base = template_revision(t)
    t.set_strip_suffixes("Ünvan", True)
    assert template_revision(t) == base  # no list yet: values are unchanged
    t.add_suffix("ŞUBESİ")
    with_one = template_revision(t)
    assert with_one != base
    t.add_suffix("MERKEZİ")
    with_two = template_revision(t)
    assert with_two != with_one
    t.set_strip_suffixes("Ünvan", False)
    assert template_revision(t) not in (with_one, with_two)


def _template():
    t = Template(id="t", name="T")
    t.add_variable("Ünvan")
    t.add_variable("Adres")
    for name in ("Ünvan", "Adres"):
        t.add_section(name, Section(1, (10, 10, 60, 20)))
    t.add_suffix("ŞUBESİ")
    t.set_strip_suffixes("Ünvan", True)
    return t


def test_read_cleans_only_opted_in_and_keeps_raw_reading():
    t = _template()
    size = (px(50), px(10))
    engine = SizeEngine({size: ("Gemlik Tekstil ŞUBESİ", 0.95)})
    values = read_by_name(t, 1, blank, engine)
    assert values["Ünvan"].value == "Gemlik Tekstil"
    assert values["Ünvan"].readings[0].text == "Gemlik Tekstil ŞUBESİ"
    assert values["Adres"].value == "Gemlik Tekstil ŞUBESİ"


def test_flagged_suggestion_is_cleaned():
    t = _template()
    size = (px(50), px(10))
    engine = SizeEngine({size: ("Gemlik Tekstil ŞUBESİ", 0.3)})
    values = read_by_name(t, 1, blank, engine)
    assert values["Ünvan"].flagged
    assert values["Ünvan"].suggestion == "Gemlik Tekstil"


def test_naming_uses_cleaned_value():
    t = _template()
    t.filename_pattern = "{Ünvan}"
    engine = SizeEngine({(px(50), px(10)): ("Gemlik Tekstil ŞUBESİ", 0.95)})
    values = read_by_name(t, 1, blank, engine)
    name, _ = build_name("{Ünvan}", values, set())
    assert name == "Gemlik Tekstil"


def test_vote_of_flagged_pages_is_cleaned_only_when_opted_in():
    from evrakci.pipeline.runs import vote
    from evrakci.pipeline.templates.values import SectionReading, VariableValue

    t = _template()

    def flagged(text):
        return VariableValue("", 0.0, None, True, text, (SectionReading(0, text, 0.4),))

    page = {k: flagged("Gemlik Tekstil ŞUBESİ") for k in t.names_by_key()}
    keys = {name: key for key, name in t.names_by_key().items()}
    result = vote(t, [page, page])
    assert result[keys["Ünvan"]].value.suggestion == "Gemlik Tekstil"
    assert result[keys["Adres"]].value.suggestion == "Gemlik Tekstil ŞUBESİ"
