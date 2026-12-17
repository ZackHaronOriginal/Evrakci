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


# -- read once (final review I3) ---------------------------------------------------------------


def _shared_template():
    from evrakci.pipeline.templates.model import Template

    t = Template(id="t", name="T")
    for name in ("A", "B", "C"):
        t.add_variable(name)
        t.add_section(name, Section(1, (0.0, 0.0, 210.0, 297.0), anchor=anchor(shared="Ortak")))
    return t


def _count_opens(monkeypatch):
    import builtins
    import io
    import os
    from pathlib import Path

    calls = []
    for owner, name in ((builtins, "open"), (io, "open"), (Path, "read_text"),
                        (Path, "read_bytes"), (Path, "open"), (os, "stat")):
        original = getattr(owner, name)

        def counted(*args, _original=original, **kwargs):
            calls.append(args[:1])
            return _original(*args, **kwargs)

        monkeypatch.setattr(owner, name, counted)
    return calls


def test_a_thousand_revisions_never_open_the_lists_file(tmp_path, monkeypatch):
    from evrakci.pipeline.templates.label_lists import TemplateMap

    store = LabelListStore(tmp_path)
    store.create("Ortak", "", ["Şube ünvanı", "Ünvanı"])
    templates = TemplateMap({"t": _shared_template()}, store.snapshot())
    first = template_revision(templates["t"], templates.lists)
    calls = _count_opens(monkeypatch)
    for _ in range(1000):
        assert template_revision(templates["t"], templates.lists) == first
    assert calls == []


def test_the_store_parses_the_file_once_per_version(tmp_path, monkeypatch):
    from pathlib import Path

    store = LabelListStore(tmp_path)
    store.create("Ortak", "", ["Şube"])
    parsed = []
    original = Path.read_text
    monkeypatch.setattr(Path, "read_text",
                        lambda self, *a, **k: parsed.append(self) or original(self, *a, **k))
    for _ in range(50):
        assert store.get("ortak").variants == ["Şube"]
        assert [item.name for item in store.all()] == ["Ortak"]
    assert len(parsed) <= 1
    store.add("Ortak", "Ünvanı")  # a write is read again, whatever the time stamp says
    assert store.get("Ortak").variants == ["Şube", "Ünvanı"]
    store.get("Ortak").variants.append("değişmez")  # callers get copies
    assert store.get("Ortak").variants == ["Şube", "Ünvanı"]


def test_a_damaged_lists_file_reads_on_without_shared_lists_and_is_named(tmp_path):
    from PIL import Image

    from evrakci.pipeline.ocr.engine import Reading, Word
    from evrakci.pipeline.templates.read import read_document

    store = LabelListStore(tmp_path)
    store.path.write_text("{bozuk", encoding="utf-8")
    lists = store.snapshot()  # never raises
    assert len(lists) == 0
    assert lists.problem.startswith(f"Etiket listeleri dosyası okunamadı: {store.path} (")
    template = _shared_template()
    template_revision(template, lists)  # no exception either

    class Engine:
        name = "fake"

        def available(self):
            return None

        def read_page(self, image):
            return [Word("Şube", (300, 400, 500, 440), 0.9)]

        def read_region(self, image):
            return Reading("Örnek", 0.9)

    values = read_document(template, 1, lambda _i: Image.new("L", (2480, 3508), 255),
                           Engine(), lists)
    for value in values.values():
        assert value.flagged and value.readings[0].problem == lists.problem
