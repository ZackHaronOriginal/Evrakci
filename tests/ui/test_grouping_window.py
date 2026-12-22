"""Content grouping in the window (Task 7a): the grouping settings in Şablonlar, "Klasör ekle…"
with its sort choice in Yükle, and the "Belirsiz kesimler" row of "Ölçüte göre seç…"."""
from __future__ import annotations

import os
import time

import pytest
from fakes import job_from_kinds, make_pdf, text_page
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QInputDialog
from test_kontrol_a import _window as kontrol_window
from test_sablon_window import _window as sablon_window

from evrakci.pipeline.job import UNCERTAIN_REASONS, GroupMark
from evrakci.pipeline.select import Criterion, evaluate
from evrakci.pipeline.templates.model import Section
from evrakci.pipeline.templates.store import TemplateStore
from evrakci.ui.kontrol_dialogs import SelectDialog
from evrakci.ui.main_window import MainWindow


# -- Şablonlar --------------------------------------------------------------------------------
@pytest.fixture
def sablon(qtbot, tmp_path):
    window = sablon_window(qtbot, tmp_path, job=False)
    screen = window.sablon
    screen.select_variable("Sicil_No")
    screen._flush_save()
    return screen


def _saved(screen):
    return TemplateStore(screen.store.root).load(screen.template.id)


def test_group_key_check_box_sets_the_flag_and_saves(sablon):
    box = sablon.side.group_key
    assert box.isVisibleTo(sablon.side) and not box.isChecked()
    box.setChecked(True)
    assert sablon.template.variable("Sicil_No").group_key
    assert _saved(sablon).variable("Sicil_No").group_key
    sablon.undo_stack.undo()  # the same undo path as "Zorunlu"
    assert not sablon.template.variable("Sicil_No").group_key
    assert not sablon.side.group_key.isChecked()
    sablon.select_variable("Firma")
    assert not sablon.side.group_key.isChecked()


def test_firm_name_check_box_sits_beside_the_key_and_is_one_undo_step(sablon):
    side = sablon.side
    assert side.firm_name.text() == "Firma adı" and side.firm_name.isVisibleTo(side)
    assert side.firm_name.parentWidget() is side.group_key.parentWidget()
    steps = sablon.undo_stack.count()
    side.firm_name.setChecked(True)
    assert sablon.template.variable("Sicil_No").firm_name
    assert _saved(sablon).variable("Sicil_No").firm_name
    assert sablon.undo_stack.count() == steps + 1
    sablon.undo_stack.undo()
    assert not sablon.template.variable("Sicil_No").firm_name and not side.firm_name.isChecked()


def test_a_variable_cannot_be_both_key_and_firm_name(sablon):
    side = sablon.side
    side.group_key.setChecked(True)
    side.firm_name.setChecked(True)  # refused by the model, said, and the box goes back
    assert not sablon.template.variable("Sicil_No").firm_name
    assert "hem gruplama anahtarı hem firma adı" in sablon.message.text()
    assert not side.firm_name.isChecked() and side.group_key.isChecked()
    side.group_key.setChecked(False)
    side.firm_name.setChecked(True)
    side.group_key.setChecked(True)
    assert not sablon.template.variable("Sicil_No").group_key and not side.group_key.isChecked()


def test_suffixes_add_and_remove_in_the_grouping_dialog(sablon):
    panel = sablon.side.grouping
    assert panel.suffix_key.text() == "Kaldırılacak ekler"
    steps = sablon.undo_stack.count()
    panel.suffix.setText("ŞUBESİ")
    panel.suffix_add.click()
    assert sablon.template.strip_suffixes == ["ŞUBESİ"] and panel.suffix.text() == ""
    assert sablon.undo_stack.count() == steps + 1
    panel.suffix.setText("MERKEZİ")
    panel.suffix.returnPressed.emit()
    assert _saved(sablon).strip_suffixes == ["ŞUBESİ", "MERKEZİ"]
    assert [panel.suffixes.item(i).text() for i in range(panel.suffixes.count())] \
        == ["ŞUBESİ", "MERKEZİ"]
    panel.suffixes.setCurrentRow(0)
    panel.suffix_remove.click()
    assert sablon.template.strip_suffixes == ["MERKEZİ"] and sablon.undo_stack.count() == steps + 3
    sablon.undo_stack.undo()
    assert panel.suffixes.count() == 2


def test_a_bad_suffix_says_why_in_the_dialog(sablon):
    panel = sablon.side.grouping
    panel.suffix_add.click()
    assert panel.error.text() == "Kaldırılacak ek boş olamaz." and not panel.error.isHidden()
    assert sablon.message.text() == ""
    panel.suffix.setText("ek")
    panel.suffix_add.click()
    panel.suffix.setText("EK")
    panel.suffix_add.click()
    assert "zaten var" in panel.error.text() and len(sablon.template.strip_suffixes) == 1


def test_ekleri_kaldir_is_per_variable_and_one_undo_step(sablon):
    panel = sablon.side.grouping
    assert panel.variables_key.text() == "Ekleri kaldır"
    rows = [(panel.variables.item(i).text(), panel.variables.item(i).checkState())
            for i in range(panel.variables.count())]
    assert [name for name, _ in rows] == ["Firma", "Sicil_No"]
    assert all(state == Qt.CheckState.Unchecked for _, state in rows)
    steps = sablon.undo_stack.count()
    panel.variables.item(1).setCheckState(Qt.CheckState.Checked)
    assert sablon.template.variable("Sicil_No").strip_suffixes
    assert not sablon.template.variable("Firma").strip_suffixes
    assert _saved(sablon).variable("Sicil_No").strip_suffixes
    assert sablon.undo_stack.count() == steps + 1
    sablon.undo_stack.undo()
    assert panel.variables.item(1).checkState() == Qt.CheckState.Unchecked


def test_the_button_opens_the_grouping_dialog(sablon, monkeypatch):
    seen = []
    monkeypatch.setattr(type(sablon.side.grouping), "exec",
                        lambda self: seen.append(self.error.text()))
    sablon.side.grouping_button.click()
    assert seen == [""]


def test_tolerance_spin_sets_the_template_and_saves(sablon):
    spin = sablon.side.grouping.tolerance
    assert spin.value() == 1 and spin.maximum() == 5
    spin.setValue(3)
    assert sablon.template.group_tolerance == 3
    assert _saved(sablon).group_tolerance == 3


def test_confidence_spin_sets_the_template_saves_and_undoes(sablon):
    spin = sablon.side.grouping.confidence
    assert spin.value() == 70 and spin.suffix() == " %"
    steps = sablon.undo_stack.count()
    spin.setValue(85)
    assert sablon.template.min_confidence == 0.85
    assert _saved(sablon).min_confidence == 0.85
    assert sablon.undo_stack.count() == steps + 1
    sablon.undo_stack.undo()
    assert sablon.template.min_confidence == 0.7 and spin.value() == 70


def test_a_template_saved_before_the_paper_size_fix_is_flagged_until_saved(sablon):
    side = sablon.side
    assert not side.paper_note.isVisibleTo(side)  # made now: nothing to check
    sablon.template.paper_checked = False  # as loaded from a file of an older version
    sablon._sync_inspector()
    assert not side.paper_note.isVisibleTo(side)  # no box drawn yet: nothing can sit off
    sablon.template.variable("Sicil_No").sections.append(Section(1, (10, 10, 50, 20)))
    sablon._sync_inspector()
    assert side.paper_note.isVisibleTo(side)
    sablon._flush_save()  # an autosave is no look at the boxes
    assert not _saved(sablon).paper_checked
    sablon.save()  # "Şablonu kaydet"
    assert _saved(sablon).paper_checked and not side.paper_note.isVisibleTo(side)


def test_suffix_hint_names_the_file_name_cut_and_the_pattern_shows_an_example(sablon):
    assert "şirket türü" in sablon.side.grouping.variables.toolTip()
    assert "{Ticaret Sicil No} - {Yeni Ünvan}" in sablon.side.pattern.placeholderText()


def test_equivalents_add_and_remove(sablon):
    panel = sablon.side.grouping
    panel.find.setText("LİMİTED ŞİRKETİ")
    panel.replace.setText("LTD. ŞTİ.")
    panel.add.click()
    assert sablon.template.equivalents == [("LİMİTED ŞİRKETİ", "LTD. ŞTİ.")]
    assert panel.find.text() == "" and panel.list.topLevelItemCount() == 1
    assert [panel.list.topLevelItem(0).text(c) for c in (0, 1)] == ["LİMİTED ŞİRKETİ", "LTD. ŞTİ."]
    panel.find.setText("VERGİ NO:")
    panel.add.click()  # an empty replacement deletes the phrase
    assert sablon.template.equivalents[1] == ("VERGİ NO:", "")
    assert _saved(sablon).equivalents == sablon.template.equivalents
    panel.list.setCurrentItem(panel.list.topLevelItem(0))
    panel.remove.click()
    assert sablon.template.equivalents == [("VERGİ NO:", "")]
    assert panel.list.topLevelItemCount() == 1


def test_a_bad_equivalent_says_why_and_keeps_what_was_typed(sablon):
    panel = sablon.side.grouping
    panel.replace.setText("x")
    panel.add.click()  # no phrase to find
    assert panel.error.text() == "Aranacak ifade boş olamaz." and not panel.error.isHidden()
    assert sablon.message.text() == ""
    assert sablon.template.equivalents == [] and panel.replace.text() == "x"
    panel.find.setText("ltd")
    panel.add.click()
    panel.find.setText("LTD")
    panel.add.click()  # the same phrase again (Turkish case folding)
    assert "eşdeğer zaten var" in panel.error.text()
    assert len(sablon.template.equivalents) == 1


# -- Yükle: Klasör ekle -----------------------------------------------------------------------
def _folder(tmp_path):
    folder = tmp_path / "taramalar"
    folder.mkdir()
    # Made in the expected order (c, a, b) with matching modification times, so creation time
    # (Windows, macOS) and modification time (Linux) agree; the pause outlasts a coarse clock.
    for name, when in (("c.pdf", 100), ("a.pdf", 200), ("b.pdf", 300)):
        path = make_pdf(folder / name, [text_page(name)])
        os.utime(path, (when, when))
        time.sleep(0.05)
    (folder / "not.txt").write_text("x")
    return folder


def _yukle(qtbot, tmp_path):
    window = MainWindow(*_stores(tmp_path), settings_path=tmp_path / "ayar.json")
    qtbot.addWidget(window)
    window.show()
    qtbot.waitUntil(lambda: window.yukle.window_ is window, timeout=3000)
    return window


def _stores(tmp_path):
    from evrakci.pipeline.store import JobStore
    return JobStore(tmp_path / "jobs"), TemplateStore(tmp_path / "tpl")


def _choose(monkeypatch, folder, label):
    monkeypatch.setattr("evrakci.ui.yukle.QFileDialog.getExistingDirectory",
                        lambda *a, **k: str(folder))
    seen = {}

    def pick(_parent, _title, text, items, current, _editable):
        seen.setdefault("items", list(items))  # the order (the first question)
        seen.setdefault("current", current)
        seen.setdefault("questions", []).append(text)
        if text == "Eşit olanlarda:":  # the tie-break: the default, file name
            return items[current], True
        return label if label is not None else items[current], True

    monkeypatch.setattr(QInputDialog, "getItem", staticmethod(pick))
    return seen


def _names(screen):
    return [b.file_name for b in screen.controller.job.batches]


@pytest.mark.parametrize(("label", "expected"), [
    (None, ["c.pdf", "a.pdf", "b.pdf"]),  # the default: creation time (modification on Linux)
    ("Oluşturma tarihi", ["c.pdf", "a.pdf", "b.pdf"]),
    ("Değiştirme tarihi", ["c.pdf", "a.pdf", "b.pdf"]),
    ("Dosya adı", ["a.pdf", "b.pdf", "c.pdf"]),
])
def test_folder_add_follows_the_chosen_order(qtbot, tmp_path, monkeypatch, label, expected):
    folder = _folder(tmp_path)
    window = _yukle(qtbot, tmp_path)
    seen = _choose(monkeypatch, folder, label)
    with qtbot.waitSignal(window.yukle.job_opened, timeout=20000):
        window.yukle.choose_folder()
    assert seen["items"] == ["Oluşturma tarihi", "Değiştirme tarihi", "Dosya adı",
                             "PDF içindeki oluşturma tarihi", "Dosya boyutu"]
    assert seen["current"] == 0
    # a time order asks what decides between equal times; the name order does not
    assert seen["questions"] == (["Sıralama:"] if label == "Dosya adı"
                                 else ["Sıralama:", "Eşit olanlarda:"])
    qtbot.waitUntil(lambda: not window.yukle.busy(), timeout=20000)
    assert _names(window.yukle) == expected  # in order, not-PDF files left out
    assert window.yukle.controller.job.name == "taramalar"


def test_folder_add_to_an_open_job_adds_batches_in_order(qtbot, tmp_path, monkeypatch):
    folder = _folder(tmp_path)
    first = make_pdf(tmp_path / "ilk.pdf", [text_page("i")])
    window = _yukle(qtbot, tmp_path)
    job = window.store.create_job("Kasım", [first])
    with qtbot.waitSignal(window.yukle.job_opened, timeout=10000):
        window.yukle.open_job(window.store.load(job.id))
    _choose(monkeypatch, folder, "Dosya adı")
    window.yukle.choose_folder()
    qtbot.waitUntil(lambda: len(_names(window.yukle)) == 4 and not window.yukle.busy(),
                    timeout=20000)
    assert _names(window.yukle) == ["ilk.pdf", "a.pdf", "b.pdf", "c.pdf"]


def test_folder_add_includes_subfolders(qtbot, tmp_path, monkeypatch):
    folder = _folder(tmp_path)
    sub = folder / "alt"
    sub.mkdir()
    os.utime(make_pdf(sub / "d.pdf", [text_page("d")]), (400, 400))
    window = _yukle(qtbot, tmp_path)
    _choose(monkeypatch, folder, "Değiştirme tarihi")
    with qtbot.waitSignal(window.yukle.job_opened, timeout=20000):
        window.yukle.choose_folder()
    qtbot.waitUntil(lambda: not window.yukle.busy(), timeout=20000)
    assert _names(window.yukle) == ["c.pdf", "a.pdf", "b.pdf", "d.pdf"]


def test_an_empty_folder_says_so_and_adds_nothing(qtbot, tmp_path, monkeypatch):
    empty = tmp_path / "bos"
    empty.mkdir()
    window = _yukle(qtbot, tmp_path)
    _choose(monkeypatch, empty, None)
    window.yukle.choose_folder()
    assert window.yukle.last_message.startswith("Bu klasörde PDF yok")
    assert window.yukle.controller is None


def test_cancelling_the_sort_choice_adds_nothing(qtbot, tmp_path, monkeypatch):
    folder = _folder(tmp_path)
    window = _yukle(qtbot, tmp_path)
    monkeypatch.setattr("evrakci.ui.yukle.QFileDialog.getExistingDirectory",
                        lambda *a, **k: str(folder))
    monkeypatch.setattr(QInputDialog, "getItem",
                        staticmethod(lambda *a, **k: ("", False)))
    window.yukle.choose_folder()
    assert window.yukle.controller is None


# -- Ölçüte göre seç…: Belirsiz kesimler -------------------------------------------------------
def _marked(qtbot, tmp_path):
    window = kontrol_window(qtbot, tmp_path, spec={"a": "pppppppp"})
    job = window.controller().job
    job.group_marks["a/2"] = GroupMark("benzer", "", True)
    job.group_marks["a/4"] = GroupMark("karisik", "", False)
    job.group_marks["a/5"] = GroupMark("okunamadi", "", True)
    job.group_marks["a/6"] = GroupMark("elle", "", True)  # not an uncertain reason
    return window, job


def test_the_kesim_row_counts_and_selects_the_marked_pages(qtbot, tmp_path):
    window, job = _marked(qtbot, tmp_path)
    dialog = SelectDialog(job, 1, (), "kesim")
    qtbot.addWidget(dialog)
    assert dialog.kind() == "kesim"
    assert dialog._counts["kesim"].text() == "3"
    name = dialog.kesim_boxes["benzer"].accessibleName()
    assert name.replace("\u00a0", " ") == "Benzer değer, 1 sayfa"
    assert dialog.kesim_count.text().endswith("3\u00a0sayfa")
    assert dialog.criterion().params == {
        "reasons": ["karisik", "benzer", "tek_sayfa", "okunamadi", "aralik", "tekrar"]}
    dialog.kesim_boxes["karisik"].setChecked(False)
    dialog.kesim_boxes["tek_sayfa"].setChecked(False)
    assert dialog.criterion().params == {"reasons": ["benzer", "okunamadi", "aralik", "tekrar"]}
    assert dialog._counts["kesim"].text() == "2"
    window.kontrol.select_matching(dialog.criterion())
    assert sorted(window.kontrol._chosen_ids()) == ["a/2", "a/5"]


def test_select_by_opens_on_the_kesim_row_and_remembers_the_result(qtbot, tmp_path, monkeypatch):
    window, job = _marked(qtbot, tmp_path)
    monkeypatch.setattr(SelectDialog, "exec", lambda self: True)
    window.kontrol.select_by("kesim")
    assert sorted(window.kontrol._chosen_ids()) == ["a/2", "a/4", "a/5"]
    criterion = window.kontrol._result[0]  # kept like the other kinds: it can become a chip
    assert criterion.kind == "kesim"
    assert evaluate(job, Criterion("kesim", {})).count() == 3


def test_the_kesim_row_says_hic_yok_without_marks(qtbot, tmp_path):
    job = job_from_kinds({"a": "pppp"})
    dialog = SelectDialog(job, 1, (), "belge")
    qtbot.addWidget(dialog)
    assert dialog._counts["kesim"].text() == "Hiç yok"


def test_every_uncertain_reason_has_a_turkish_word():
    from evrakci.ui import kontrol_paint

    assert set(SelectDialog.KESIM_WORDS) == set(UNCERTAIN_REASONS)
    assert set(UNCERTAIN_REASONS) <= set(kontrol_paint.MARK_WORDS)
    word = "Aralık sınırı"
    assert SelectDialog.KESIM_WORDS["aralik"] == kontrol_paint.MARK_WORDS["aralik"] == word


def test_folder_add_by_the_pdf_date_reads_the_dates_in_a_worker(qtbot, tmp_path, monkeypatch):
    import threading

    from evrakci.pipeline import inputs

    folder = _folder(tmp_path)
    window = _yukle(qtbot, tmp_path)
    dates = {"a.pdf": 3.0, "b.pdf": 1.0, "c.pdf": 2.0}
    threads = []

    def date(path):
        threads.append(threading.current_thread() is threading.main_thread())
        return dates.get(path.name)

    monkeypatch.setattr(inputs, "pdf_creation_date", date)
    _choose(monkeypatch, folder, "PDF içindeki oluşturma tarihi")
    with qtbot.waitSignal(window.yukle.job_opened, timeout=20000):
        window.yukle.choose_folder()
    qtbot.waitUntil(lambda: not window.yukle.busy(), timeout=20000)
    assert _names(window.yukle) == ["b.pdf", "c.pdf", "a.pdf"]
    assert threads and not any(threads)  # never on the window thread
