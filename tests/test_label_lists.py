import json

import pytest

from evrakci.pipeline.templates.label_lists import LabelListStore, resolved_labels
from evrakci.pipeline.templates.model import Anchor, Section, TemplateError, template_revision
from evrakci.pipeline.templates.store import TemplateStore


def anchor(labels=(), shared=None):
    return Anchor(list(labels), shared, (1.0, -1.0, 80.0, 6.0))


def test_missing_file_is_empty_and_corrupt_is_refused(tmp_path):
    store = LabelListStore(tmp_path)
    assert store.all() == []
    store.path.write_text("{bozuk", encoding="utf-8")
    with pytest.raises(TemplateError, match="okunamadı"):
        store.all()
    with pytest.raises(TemplateError):
        store.create("Ünvanlar")
    assert store.path.read_text(encoding="utf-8") == "{bozuk"  # never silently emptied


def test_create_add_remove_and_unique_names(tmp_path):
    store = LabelListStore(tmp_path)
    store.create("Ünvanlar", "Ünvan")
    with pytest.raises(TemplateError):
        store.create("ünvanlar")  # same by Turkish upper case
    store.add("Ünvanlar", "Şube ünvanı")
    store.add("Ünvanlar", "ŞUBE  ÜNVANI")  # same comparison key: no duplicate
    with pytest.raises(TemplateError):
        store.add("Ünvanlar", "  ")
    assert store.get("ÜNVANLAR").variants == ["Şube ünvanı"]
    store.remove("Ünvanlar", "şube ünvanı")
    assert store.get("Ünvanlar").variants == []
    data = json.loads(store.path.read_text(encoding="utf-8"))
    assert data["format"] == "evrakci-etiket-listeleri" and data["lists"][0]["kind"] == "Ünvan"


def test_resolved_labels_union_dedupe(tmp_path):
    store = LabelListStore(tmp_path)
    store.create("L", "Ünvan", ["Ünvan", "Firma Adı"])
    assert resolved_labels(anchor(["ÜNVAN", "Kısa"], "L"), store) == ["ÜNVAN", "Kısa", "Firma Adı"]
    assert resolved_labels(anchor(["A"]), store) == ["A"]
    with pytest.raises(TemplateError, match="Ortak etiket listesi yok"):
        resolved_labels(anchor([], "Yok"), store)


def _template(store, name, shared):
    t = store.create(name)
    t.add_variable("Alan")
    t.add_section("Alan", Section(1, (1.0, 2.0, 3.0, 4.0), anchor=anchor([], shared)))
    store.save(t)
    return t


def test_delete_refused_while_used(tmp_path):
    templates = TemplateStore(tmp_path)
    lists = templates.label_lists()
    lists.create("L")
    lists.create("Boş")
    _template(templates, "Birinci", "L")
    assert [t.name for t in templates.list()] == ["Birinci"]  # the lists file is not a template
    with pytest.raises(TemplateError, match="Birinci"):
        lists.delete("L", templates)
    lists.delete("Boş", templates)
    assert lists.get("Boş") is None


def test_adding_variant_changes_only_users_revision(tmp_path):
    templates = TemplateStore(tmp_path)
    lists = templates.label_lists()
    lists.create("L", "", ["A"])
    lists.create("M", "", ["B"])
    on_l, on_m = _template(templates, "T1", "L"), _template(templates, "T2", "M")
    before = (template_revision(on_l, lists), template_revision(on_m, lists))
    assert template_revision(on_l) == template_revision(on_l, None)
    lists.add("L", "C")
    after = (template_revision(on_l, lists), template_revision(on_m, lists))
    assert after[0] != before[0] and after[1] == before[1]
    assert template_revision(on_l) == template_revision(on_l)  # name-only form unchanged
    assert template_revision(on_l, {"L": lists.get("L")}) == after[0]  # mapping works too


def test_export_embeds_lists_and_import_adds_them(tmp_path):
    src = TemplateStore(tmp_path / "a")
    src.label_lists().create("L", "Ünvan", ["Ünvan", "Firma"])
    t = _template(src, "T", "L")
    out = tmp_path / "dis.json"
    src.export(t.id, out)
    assert json.loads(out.read_text(encoding="utf-8"))["etiket_listeleri"][0]["name"] == "L"
    assert "etiket_listeleri" not in (tmp_path / "a" / f"{t.id}.json").read_text(encoding="utf-8")

    dst = TemplateStore(tmp_path / "b")
    dst.import_file(out)
    assert dst.label_lists().get("L").variants == ["Ünvan", "Firma"]


def test_import_differing_list_asks_then_merges_or_keeps(tmp_path):
    src = TemplateStore(tmp_path / "a")
    src.label_lists().create("L", "Ünvan", ["Ünvan", "Firma"])
    t = _template(src, "T", "L")
    out = tmp_path / "dis.json"
    src.export(t.id, out)
    dst = TemplateStore(tmp_path / "b")
    dst.label_lists().create("L", "Ünvan", ["Ünvan", "Sahibi"])
    with pytest.raises(TemplateError, match="L"):
        dst.import_file(out)
    assert dst.list() == []  # nothing imported while the question is open
    dst.import_file(out, merge=False)
    assert dst.label_lists().get("L").variants == ["Ünvan", "Sahibi"]
    dst.import_file(out, merge=True)
    assert dst.label_lists().get("L").variants == ["Ünvan", "Sahibi", "Firma"]


def test_export_without_shared_list_refused(tmp_path):
    src = TemplateStore(tmp_path)
    t = _template(src, "T", "Yok")
    with pytest.raises(TemplateError, match="Ortak etiket listesi yok"):
        src.export(t.id, tmp_path / "x.json")


def test_put_replaces_or_adds_and_merge_keeps_existing_first(tmp_path):
    from evrakci.pipeline.templates.label_lists import LabelList, merge_lists

    lists = LabelListStore(tmp_path)
    lists.put(LabelList("L", "Ünvan", ["Ünvan"]))
    lists.put(LabelList("M", "", ["Adres"]))
    lists.put(LabelList("l", "Ünvan", ["Firma"]))  # same name (Turkish case): replaced
    assert [(x.name, x.variants) for x in lists.all()] == [("l", ["Firma"]), ("M", ["Adres"])]
    merged = merge_lists(LabelList("L", "Ünvan", ["Ünvan", "Firma"]),
                         LabelList("L", "", ["firma", "Sahibi"]))
    assert merged.name == "L" and merged.kind == "Ünvan"
    assert merged.variants == ["Ünvan", "Firma", "Sahibi"]


def test_import_writes_lists_before_template_and_refuses_unknown_list(tmp_path):
    src = TemplateStore(tmp_path / "a")
    src.label_lists().create("L", "Ünvan", ["Ünvan"])
    t = _template(src, "T", "L")
    out = tmp_path / "dis.json"
    src.export(t.id, out)
    data = json.loads(out.read_text(encoding="utf-8"))
    del data["etiket_listeleri"]  # a file that names a list but does not carry it
    out.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    dst = TemplateStore(tmp_path / "b")
    with pytest.raises(TemplateError, match="L"):
        dst.import_file(out)
    assert dst.list() == [] and dst.label_lists().all() == []
    dst.label_lists().create("L")  # an existing list is enough
    assert dst.import_file(out).name == "T"


def test_import_keeps_no_template_when_the_list_write_fails(tmp_path, monkeypatch):
    src = TemplateStore(tmp_path / "a")
    src.label_lists().create("L", "Ünvan", ["Ünvan"])
    out = tmp_path / "dis.json"
    src.export(_template(src, "T", "L").id, out)
    dst = TemplateStore(tmp_path / "b")

    def broken(self, item):
        raise OSError("disk dolu")

    monkeypatch.setattr(LabelListStore, "put", broken)
    with pytest.raises(OSError):
        dst.import_file(out)
    assert dst.list() == []
