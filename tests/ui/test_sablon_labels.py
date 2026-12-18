"""Label reading in Şablonlar (Task 11): "Etikete göre bul" and the fields it shows, "Dene" drawing
the found label and the range, the shared list dialog, "Biçimler". Every change is one undo step."""
from __future__ import annotations

import pytest
from test_sablon_window import _window

from evrakci.pipeline.ocr.engine import Reading, Word
from evrakci.pipeline.templates.store import TemplateStore
from evrakci.ui import actions
from evrakci.ui.sablon_label_card import NO_LIST, SHAPE_HINT

LABEL_PX = (300, 380, 520, 440)  # the label's words on the example page, 300 dpi
SEARCH_MM = (20.0, 30.0, 80.0, 40.0)  # the box drawn on the page: the search area


class LabelEngine:
    """Finds one label word at LABEL_PX and reads every crop as a firm's name."""

    name = "sahte"

    def __init__(self) -> None:
        self.found = True

    def available(self):
        return None

    def read_page(self, image):
        return [Word("Ünvanı", LABEL_PX, 0.95)] if self.found else []

    def read_region(self, image):
        return Reading("Örnek Ltd.", 0.95)


@pytest.fixture
def screen(qtbot, tmp_path):
    window = _window(qtbot, tmp_path)
    engine = LabelEngine()
    window.sablon.engine = lambda: engine
    screen = window.sablon
    screen.engine_ = engine
    qtbot.waitUntil(lambda: screen._read_task is None, timeout=15000)
    screen.select_variable("Firma")
    screen.set_example(1)
    screen.add_box(SEARCH_MM)
    qtbot.waitUntil(lambda: screen._read_task is None, timeout=15000)
    return screen


def _wait(qtbot, screen):
    qtbot.waitUntil(lambda: screen._read_task is None and not screen._read_timer.isActive(),
                    timeout=15000)


def _section(screen):
    return screen.template.variable("Firma").sections[0]


def _saved(screen):
    return TemplateStore(screen.store.root).load(screen.template.id)


def _type_labels(screen, text):
    screen.side.label.labels.setPlainText(text)
    screen.side.label.labels.editingFinished.emit()


def _steps(screen):
    return screen.undo_stack.count()


def _label_on(qtbot, screen, labels="Ünvanı"):
    screen.side.label_mode.setChecked(True)
    _type_labels(screen, labels)
    _wait(qtbot, screen)


def test_the_check_box_switches_the_box_to_a_search_area_and_shows_the_fields(screen):
    side = screen.side
    assert side.label_mode.isVisibleTo(side) and not side.label_mode.isChecked()
    assert not side.label.isVisibleTo(side)
    assert side.geometry_label.text() == "X, Y, genişlik, yükseklik (mm)"
    steps = _steps(screen)
    side.label_mode.setChecked(True)
    assert side.label.isVisibleTo(side)
    assert side.geometry_label.text().startswith("Arama alanı")
    card = side.label
    assert card.labels_key.text() == "Etiketler" and card.shared_key.text() == "Ortak liste"
    assert card.shared_edit.text() == "Düzenle…" and card.range_key.text() == "Okunacak aralık (mm)"
    assert (card.right.text(), card.below.text()) == ("Sağında", "Altında")
    assert card.strip.text() == "Yalnızca şerit oku" and card.gap_key.text() == "Boşluk (mm)"
    assert card.sensitive.text() == "Hassas alan" and len(card.spins) == 4
    assert card.shared.itemText(0) == NO_LIST
    # without a label there is nothing to save yet: the template and its history are untouched
    assert _section(screen).anchor is None and _steps(screen) == steps


def test_typing_the_first_label_makes_a_label_section_in_one_undo_step(screen):
    steps = _steps(screen)
    screen.side.label_mode.setChecked(True)
    _type_labels(screen, "Şube ünvanı\nÜnvanı\n")
    anchor = _section(screen).anchor
    assert anchor.labels == ["Şube ünvanı", "Ünvanı"] and anchor.shared is None
    # Sağında is the starting range: to the search area's right edge
    assert anchor.range_mm[0] == 1.0
    assert anchor.range_mm[2] in (38.0, round(SEARCH_MM[2] - LABEL_PX[2] / 300 * 25.4, 2))
    assert _steps(screen) == steps + 1
    assert _saved(screen).variable("Firma").sections[0].anchor.labels == ["Şube ünvanı", "Ünvanı"]
    assert [ln for ln in screen.side.label.labels.toPlainText().splitlines()] \
        == ["Şube ünvanı", "Ünvanı"]
    screen.undo_stack.undo()
    assert _section(screen).anchor is None and _steps(screen) == steps + 1
    assert not screen.side.label_mode.isChecked() and not screen.side.label.isVisibleTo(screen.side)


def test_unchecking_goes_back_to_a_plain_box_in_one_step(screen, qtbot):
    _label_on(qtbot, screen)
    steps = _steps(screen)
    screen.side.label_mode.setChecked(False)
    assert _section(screen).anchor is None and _steps(screen) == steps + 1
    screen.undo_stack.undo()
    assert _section(screen).anchor is not None
    assert screen.side.label_mode.isChecked() and screen.side.label.isVisibleTo(screen.side)


def test_a_label_check_box_that_was_never_filled_is_dropped_with_the_selection(screen):
    screen.side.label_mode.setChecked(True)
    screen.select_variable("Sicil_No")
    screen.select_section("Firma", 0)
    assert not screen.side.label_mode.isChecked()


def test_no_new_tab_and_no_new_command(screen):
    assert list(actions.TABS) == ["yukle", "kontrol", "sablonlar", "degerler", "disa_aktar",
                                  "rehber"]
    assert not [s for s in actions.SPECS if "etiket" in s.id or "bicim" in s.id]


def test_sagında_and_altında_follow_the_label_as_measured_on_the_example(screen, qtbot):
    _label_on(qtbot, screen)
    assert screen._finding(0) is not None
    card = screen.side.label
    steps = _steps(screen)
    card.right.click()
    h = (LABEL_PX[3] - LABEL_PX[1]) / 300 * 25.4
    edge = SEARCH_MM[2] - LABEL_PX[2] / 300 * 25.4  # the search area's edge from the label's
    assert _section(screen).anchor.range_mm == pytest.approx(
        (1.0, -1.0, round(edge, 2), round(h, 2) + 1.0))
    assert _steps(screen) == steps + 1
    card.below.click()
    w = (LABEL_PX[2] - LABEL_PX[0]) / 300 * 25.4
    got = _section(screen).anchor.range_mm
    assert got == pytest.approx((-round(w, 2), round(h, 2), round(edge, 2), round(h, 2) + 12.0),
                                abs=0.02)
    assert [spin.value() for spin in card.spins] == pytest.approx(list(got), abs=0.01)
    assert _steps(screen) == steps + 2
    screen.undo_stack.undo()
    assert _section(screen).anchor.range_mm[1] == pytest.approx(-1.0)


def test_the_range_fields_edit_the_range_and_a_bad_range_is_refused(screen, qtbot):
    _label_on(qtbot, screen)
    card, steps = screen.side.label, _steps(screen)
    card.spins[2].setValue(60.0)
    assert _section(screen).anchor.range_mm[2] == 60.0 and _steps(screen) == steps + 1
    card.spins[0].setValue(70.0)  # left of the right edge no more: refused, said, shown back
    assert _section(screen).anchor.range_mm[0] == 1.0
    assert "Geçersiz değer aralığı" in screen.message.text()
    assert card.spins[0].value() == 1.0


def test_strip_gap_and_sensitive_are_one_step_each(screen, qtbot):
    _label_on(qtbot, screen)
    card, steps = screen.side.label, _steps(screen)
    card.strip.setChecked(True)
    assert _section(screen).anchor.strip and _steps(screen) == steps + 1
    card.gap.setValue(12.0)
    assert _section(screen).anchor.gap_mm == 12.0 and _steps(screen) == steps + 2
    card.sensitive.setChecked(True)
    assert _section(screen).sensitive and _steps(screen) == steps + 3
    saved = _saved(screen).variable("Firma").sections[0]
    assert saved.anchor.strip and saved.anchor.gap_mm == 12.0 and saved.sensitive
    for _ in range(3):
        screen.undo_stack.undo()
    assert not _section(screen).anchor.strip and not _section(screen).sensitive
    assert _section(screen).anchor.gap_mm == 8.0


def test_a_strip_under_the_label_is_refused_with_the_models_sentence(screen, qtbot):
    _label_on(qtbot, screen)
    card = screen.side.label
    card.below.click()
    steps = _steps(screen)
    card.strip.setChecked(True)
    assert "Şerit" in screen.message.text() and not _section(screen).anchor.strip
    assert not card.strip.isChecked() and _steps(screen) == steps


def test_dene_outlines_the_found_label_and_draws_the_range(screen, qtbot):
    _label_on(qtbot, screen)
    overlay = screen.canvas.overlay()
    assert overlay is not None and overlay.problem == ""
    x0, y0, x1, y1 = (v / 300 * 25.4 for v in LABEL_PX)
    assert overlay.label == pytest.approx((x0, y0, x1, y1), abs=0.01)
    assert overlay.region is not None
    assert overlay.region[0] == pytest.approx(x1 + 1.0, abs=0.05)  # the range starts at +1 mm
    assert overlay.area == SEARCH_MM
    screen.select_variable("Firma")  # no box chosen: nothing drawn
    assert screen.canvas.overlay() is None


def test_dene_with_a_missing_label_shows_the_problem_text(screen, qtbot):
    screen.engine_.found = False
    _label_on(qtbot, screen)
    overlay = screen.canvas.overlay()
    assert overlay is not None and overlay.label is None and overlay.region is None
    assert overlay.problem == "Etiket bulunamadı: Ünvanı"


def test_a_label_with_nothing_beside_it_says_so(screen, qtbot, monkeypatch):
    monkeypatch.setattr(type(screen.engine_), "read_region",
                        lambda self, image: Reading("", 0.0))
    _label_on(qtbot, screen)
    assert screen.canvas.overlay().problem == "Etiketin yanında yazı yok."


def test_try_all_examples_draws_the_overlay_too(screen, qtbot):
    _label_on(qtbot, screen)
    screen.findings = {}
    screen.canvas.set_overlay(None)
    screen.read_all_examples()
    qtbot.waitUntil(lambda: screen._all_task is None, timeout=15000)
    assert screen.canvas.overlay() is not None and screen.canvas.overlay().label is not None


# -- shared lists -----------------------------------------------------------------------------
def test_the_shared_list_combo_lists_the_lists_and_choosing_one_is_one_step(screen, qtbot):
    screen.store.label_lists().create("Ünvan etiketleri", "Ünvan", ["Firma ünvanı"])
    _label_on(qtbot, screen)
    card, steps = screen.side.label, _steps(screen)
    assert [card.shared.itemText(i) for i in range(card.shared.count())] \
        == [NO_LIST, "Ünvan etiketleri"]
    card.shared.setCurrentIndex(1)
    card.shared.activated.emit(1)
    assert _section(screen).anchor.shared == "Ünvan etiketleri" and _steps(screen) == steps + 1
    card.shared.setCurrentIndex(0)
    card.shared.activated.emit(0)
    assert _section(screen).anchor.shared is None and _steps(screen) == steps + 2


def test_düzenle_opens_the_dialog_of_the_chosen_list_and_edits_the_store(screen, qtbot,
                                                                        monkeypatch):
    lists = screen.store.label_lists()
    lists.create("Ünvan etiketleri", "Ünvan", ["Firma ünvanı"])
    _label_on(qtbot, screen)
    card = screen.side.label
    card.shared.setCurrentIndex(1)
    card.shared.activated.emit(1)
    seen = []
    dialog = screen.label_dialog
    monkeypatch.setattr(type(dialog), "exec", lambda self: seen.append(
        [self.list.item(i).text() for i in range(self.list.count())]))
    card.shared_edit.click()
    assert seen == [["Firma ünvanı"]] and dialog.edit_box.isVisibleTo(dialog)
    dialog.entry.setText("Ticaret ünvanı")
    dialog.add.click()
    assert lists.get("Ünvan etiketleri").variants == ["Firma ünvanı", "Ticaret ünvanı"]
    assert dialog.list.count() == 2 and dialog.entry.text() == ""
    dialog.list.setCurrentRow(0)
    dialog.remove.click()
    assert lists.get("Ünvan etiketleri").variants == ["Ticaret ünvanı"]
    dialog.entry.setText("Ticaret ünvanı")
    dialog.add.click()  # already there: the store's sentence is said in the dialog, nothing breaks
    dialog.variant_removed.emit("Yok böyle")
    assert "listede yok" in dialog.error.text()


def test_düzenle_with_no_list_makes_one_and_the_section_uses_it(screen, qtbot, monkeypatch):
    _label_on(qtbot, screen)
    dialog = screen.label_dialog
    monkeypatch.setattr(type(dialog), "exec", lambda self: None)
    screen.side.label.shared_edit.click()
    assert dialog.new_box.isVisibleTo(dialog) and not dialog.edit_box.isVisibleTo(dialog)
    steps = _steps(screen)
    dialog.name.setText("Adres etiketleri")
    dialog.kind.setText("Adres")
    dialog.create.click()
    assert screen.store.label_lists().get("Adres etiketleri").kind == "Adres"
    assert _section(screen).anchor.shared == "Adres etiketleri" and _steps(screen) == steps + 1
    assert dialog.edit_box.isVisibleTo(dialog)
    dialog.name.setText("adres etiketleri")  # the same name again
    dialog.show_list(None)
    dialog.create.click()
    assert "zaten var" in dialog.error.text()


# -- Biçimler ---------------------------------------------------------------------------------
def test_shapes_button_opens_a_dialog_with_the_hint(screen, monkeypatch):
    seen = []
    monkeypatch.setattr(type(screen.side.shapes), "exec",
                        lambda self: seen.append((self.hint.text(), self.error.text())))
    assert screen.side.shapes_button.text() == "Biçimler…"
    screen.side.shapes_button.click()
    assert seen == [("# rakam, @ harf, * herhangi bir karakter; ardından + bir ya da daha "
                      "çok, {3-4} 3 ile 4 arası, {16} tam 16, {3-} 3 ya da daha çok", "")]
    assert SHAPE_HINT == seen[0][0]


def test_shapes_add_and_remove_in_one_step_each(screen):
    card = screen.side.shapes
    steps = _steps(screen)
    card.entry.setText("####")
    card.add.click()
    assert screen.template.variable("Firma").shapes == ["####"] and _steps(screen) == steps + 1
    assert card.entry.text() == "" and card.list.count() == 1
    card.entry.setText("@+/#+")
    card.entry.returnPressed.emit()
    assert _saved(screen).variable("Firma").shapes == ["####", "@+/#+"]
    card.list.setCurrentRow(0)
    card.remove.click()
    assert screen.template.variable("Firma").shapes == ["@+/#+"] and _steps(screen) == steps + 3
    screen.undo_stack.undo()
    assert screen.template.variable("Firma").shapes == ["####", "@+/#+"]
    assert card.list.count() == 2
    assert screen.side.shapes_button.text() == "Biçimler (2)…"


def test_a_rule_is_built_from_kind_and_length(screen):
    card = screen.side.shapes
    card.kind.setCurrentText("Tam sayı")
    card.least.setValue(16)
    card.most.setValue(16)
    card.build.click()
    card.kind.setCurrentText("Tam sayı")
    card.least.setValue(3)
    card.most.setValue(4)
    card.build.click()
    card.kind.setCurrentText("Metin")
    card.least.setValue(0)
    card.most.setValue(0)  # 0: no limit
    card.build.click()
    assert screen.template.variable("Firma").shapes == ["#{16}", "#{3-4}", "*+"]
    card.kind.setCurrentText("Tarih")
    assert not card.least.isEnabled() and not card.most.isEnabled()
    card.build.click()
    assert screen.template.variable("Firma").shapes[-1] == "##.##.####"


def test_compare_only_the_first_characters_in_one_step(screen):
    card = screen.side.shapes
    steps = _steps(screen)
    card.compare.setValue(11)
    card.compare.editingFinished.emit()
    assert screen.template.variable("Firma").compare_chars == 11 and _steps(screen) == steps + 1
    assert _saved(screen).variable("Firma").compare_chars == 11
    screen.undo_stack.undo()
    assert screen.template.variable("Firma").compare_chars == 0 and card.compare.value() == 0


def test_a_bad_shape_is_said_in_the_card_and_what_was_typed_stays(screen):
    card = screen.side.shapes
    card.entry.setText("   ")
    card.add.click()
    assert card.error.text() and not card.error.isHidden()
    assert screen.message.text() == "" and screen.template.variable("Firma").shapes == []
    card.entry.textEdited.emit("#")
    assert card.error.isHidden()
    card.entry.setText("###")
    card.add.click()
    card.entry.setText("###")
    card.add.click()
    assert "zaten var" in card.error.text()
