import json

import pytest

from evrakci.cli import main
from evrakci.pipeline.templates.model import (
    Section,
    Template,
    TemplateError,
    needs_paper_check,
    template_from_dict,
    template_revision,
    template_to_dict,
)


def make():
    template = Template(id="t1", name="Belge")
    template.add_variable("VKN")
    template.add_variable("Ünvan")
    template.variable("VKN").sections.append(Section(1, (10, 10, 50, 20)))
    return template


def test_defaults_and_plain_dict_has_no_new_keys():
    template = make()
    assert template.equivalents == [] and template.group_tolerance == 1
    assert template.group_keys() == []
    data = template_to_dict(template)
    assert "equivalents" not in data and "group_tolerance" not in data
    assert all("group_key" not in v for v in data["variables"])
    assert template_to_dict(template_from_dict(data)) == data


def test_round_trip_with_all_settings():
    template = make()
    template.set_group_key("VKN", True)
    template.add_equivalent("LİMİTED ŞİRKETİ", "LTD. ŞTİ.")
    template.add_equivalent("VERGİ NO:", "")
    template.set_group_tolerance(2)
    data = json.loads(json.dumps(template_to_dict(template)))
    assert data["variables"][0]["group_key"] is True
    assert "group_key" not in data["variables"][1]
    loaded = template_from_dict(data)
    assert [v.name for v in loaded.group_keys()] == ["VKN"]
    assert loaded.equivalents == [("LİMİTED ŞİRKETİ", "LTD. ŞTİ."), ("VERGİ NO:", "")]
    assert loaded.group_tolerance == 2
    assert template_to_dict(loaded) == data


def test_old_dict_loads_with_defaults():
    data = template_to_dict(make())
    loaded = template_from_dict(data)
    assert loaded.group_tolerance == 1 and loaded.equivalents == []
    assert not loaded.variable("VKN").group_key


def test_add_equivalent_validation():
    template = make()
    with pytest.raises(TemplateError):
        template.add_equivalent("", "x")
    with pytest.raises(TemplateError):
        template.add_equivalent("  ", "x")
    template.add_equivalent("ltd", "LTD.")
    with pytest.raises(TemplateError):
        template.add_equivalent("LTD", "x")
    template.add_equivalent("ışık", "a")
    with pytest.raises(TemplateError):
        template.add_equivalent("IŞIK", "b")  # Turkish: ı and I are the same letter
    template.add_equivalent("ilk", "b")
    with pytest.raises(TemplateError):
        template.add_equivalent("İLK", "c")
    with pytest.raises(TemplateError):
        template.add_equivalent(5, "x")


def test_remove_equivalent():
    template = make()
    template.add_equivalent("a", "b")
    template.add_equivalent("c", "d")
    template.remove_equivalent(0)
    assert template.equivalents == [("c", "d")]
    with pytest.raises(TemplateError):
        template.remove_equivalent(3)


def test_tolerance_range():
    template = make()
    for bad in (6, -1, 1.5, True, "1"):
        with pytest.raises(TemplateError):
            template.set_group_tolerance(bad)
    for good in (0, 5):
        template.set_group_tolerance(good)
        assert template.group_tolerance == good


def test_unknown_variable_for_group_key():
    with pytest.raises(TemplateError):
        make().set_group_key("Yok", True)


def test_revision_unchanged_by_grouping_settings():
    template = make()
    before = template_revision(template)
    template.set_group_key("VKN", True)
    template.add_equivalent("a", "b")
    template.set_group_tolerance(3)
    assert template_revision(template) == before


@pytest.mark.parametrize("patch", [
    {"equivalents": "x"}, {"equivalents": [["a"]]}, {"equivalents": [["a", 1]]},
    {"equivalents": [["", "b"]]}, {"equivalents": [["a", "b"], ["A", "c"]]},
    {"group_tolerance": 9}, {"group_tolerance": "1"}, {"group_tolerance": True},
])
def test_bad_file_values(patch):
    data = template_to_dict(make()) | patch
    with pytest.raises(TemplateError):
        template_from_dict(data)


def test_bad_group_key_type():
    data = template_to_dict(make())
    data["variables"][0]["group_key"] = "evet"
    with pytest.raises(TemplateError, match="Şablon dosyası bozuk"):
        template_from_dict(data)


def runner(tmp_path):
    root = str(tmp_path / "sablonlar")

    def run(*args):
        return main(["--sablon-kok", root, "sablon", *args])

    return run


def test_cli_commands(tmp_path, capsys):
    run = runner(tmp_path)
    assert run("olustur", "Belge") == 0
    tid = capsys.readouterr().out.strip().splitlines()[-1]
    assert run("degisken-ekle", tid, "VKN") == 0
    assert run("anahtar", tid, "VKN", "acik") == 0
    assert run("esdeger", tid, "ekle", "LİMİTED ŞİRKETİ", "LTD. ŞTİ.") == 0
    assert run("esdeger", tid, "ekle", "VERGİ NO:", "") == 0
    assert run("benzerlik", tid, "2") == 0
    capsys.readouterr()
    assert run("goster", tid, "--json") == 0
    data = json.loads(capsys.readouterr().out)
    assert data["variables"][0]["group_key"] is True
    assert data["equivalents"] == [["LİMİTED ŞİRKETİ", "LTD. ŞTİ."], ["VERGİ NO:", ""]]
    assert data["group_tolerance"] == 2
    assert run("esdeger", tid, "listele") == 0
    out = capsys.readouterr().out
    assert "1. LİMİTED ŞİRKETİ → LTD. ŞTİ." in out
    assert run("esdeger", tid, "kaldir", "1") == 0
    assert run("esdeger", tid, "listele") == 0
    out = capsys.readouterr().out
    assert "LİMİTED" not in out and "VERGİ NO:" in out
    assert run("anahtar", tid, "VKN", "kapali") == 0
    capsys.readouterr()
    assert run("goster", tid, "--json") == 0
    assert "group_key" not in json.loads(capsys.readouterr().out)["variables"][0]


def test_cli_errors(tmp_path, capsys):
    run = runner(tmp_path)
    assert run("olustur", "Belge") == 0
    tid = capsys.readouterr().out.strip().splitlines()[-1]
    assert run("esdeger", tid, "ekle", "", "x") == 2
    assert run("esdeger", tid, "ekle", "a") == 2  # missing replacement
    assert run("esdeger", tid, "kaldir", "5") == 2
    assert run("esdeger", tid, "kaldir", "abc") == 2
    assert run("benzerlik", tid, "6") == 2
    assert run("anahtar", tid, "Yok", "acik") == 2


def test_paper_checked_is_kept_and_a_file_without_it_needs_a_look():
    template = make()
    assert template.paper_checked and not needs_paper_check(template)
    data = template_to_dict(template)
    assert data["paper_checked"] is True
    del data["paper_checked"]  # a file saved before scans were measured at their paper size
    old = template_from_dict(data)
    assert not old.paper_checked and needs_paper_check(old)
    assert "paper_checked" not in template_to_dict(old)  # an autosave keeps asking
    old.variables.clear()
    assert not needs_paper_check(old)  # no box: nothing can sit off
    with pytest.raises(TemplateError):
        template_from_dict({**data, "paper_checked": "evet"})


def test_cli_show_warns_about_a_template_saved_before_the_paper_size_fix(tmp_path, capsys):
    template = make()
    template.id = "0a1b2c3d4e"  # the store takes hex ids only
    data = template_to_dict(template)
    del data["paper_checked"]
    folder = tmp_path / "sablonlar"
    folder.mkdir()
    (folder / f"{template.id}.json").write_text(json.dumps(data), encoding="utf-8")
    run = runner(tmp_path)
    assert run("goster", template.id) == 0
    assert "Uyarı: Bu şablon, taramalar gerçek kâğıt boyutuyla" in capsys.readouterr().out
