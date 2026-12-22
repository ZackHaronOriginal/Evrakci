"""What Şablonlar shows and enables, kept in step with its state: the canvas or an empty state,
the inspector, the registry actions (so none stays disabled when usable) and the status bar line
(example, cursor or box position, save state, reads that need a check).

A mixin of `SablonScreen`; every `_sync_*` reads the screen's state and changes only widgets.
"""

from __future__ import annotations

import re

from evrakci.pipeline.templates.model import needs_paper_check
from evrakci.pipeline.templates.read import flagged_count
from evrakci.ui import actions
from evrakci.ui import sablon_read as reading
from evrakci.ui.sablon_canvas import fmt_mm
from evrakci.ui.sablon_inspector import InspectorState

_AT = {0: "da", 1: "de", 2: "de", 3: "te", 4: "te", 5: "te", 6: "da", 7: "de", 8: "de", 9: "da"}
_AT_TENS = {1: "da", 2: "de", 3: "da", 4: "ta", 5: "de", 6: "ta", 7: "te", 8: "de", 9: "da"}


def locative(number: int) -> str:
    """The suffix after a number read aloud: 3'te, 6'da, 40'ta, 100'de."""
    ones, tens = number % 10, number // 10 % 10
    if ones:
        return _AT[ones]
    return _AT_TENS[tens] if tens else "de"


def drawn_on(example: str | None) -> str:
    """", Örnek 3'te çizildi" from the example a section was drawn on (F-sablonlar-41);
    nothing when the stored name has no document number."""
    found = re.search(r"Belge (\d+)", example or "")
    if not found:
        return ""
    number = int(found.group(1))
    return f", Örnek {number}'{locative(number)} çizildi"


class Syncing:
    def _sync_all(self) -> None:
        self._sync_state()
        self._sync_inspector()
        self._sync_actions()
        self._sync_status()

    def _sync_state(self) -> None:
        """Canvas, or an empty state (A `empty`; no example page is a state A does not draw)."""
        has_template = self.template is not None
        has_page = self.canvas.has_page()
        if has_page and has_template:
            self.stack.setCurrentWidget(self.well)
        else:
            self.stack.setCurrentWidget(self.empty_frame)
            controller = self.controller()
            if not has_template:
                note = (f"Örnek sayfalar açık işten gelir: {controller.job.name}."
                        if controller is not None else
                        "Örnek sayfalar için önce Yükle sekmesinden bir iş açın.")
                self.empty.show_state(
                    "layout-template", "Henüz şablon yok",
                    "Örnek bir sayfada her bilginin çevresine kutu çizin.",
                    ("Yeni şablon oluştur", "plus", self.new_template),
                    ("Rehber'i aç", "book-open", self._open_guide), note)
            else:
                self.empty.show_state(
                    "layout-template", "Örnek sayfa yok",
                    "Kutuları çizmek için bir iş açın; örnek sayfalar o işten gelir.",
                    ("Yükle'ye git", "upload", self._open_upload), None, "")
        self.bar.setVisible(has_template and has_page)
        self.side.allow(has_template)
        if hasattr(self.window_, "set_zoom_visible"):  # nothing to zoom in the empty states
            self.window_.set_zoom_visible("sablonlar", has_template and has_page)

    def _open_guide(self) -> None:
        if self.window_ is not None:
            self.window_.show_tab("rehber")

    def _open_upload(self) -> None:
        if self.window_ is not None:
            self.window_.show_tab("yukle")

    def _sync_inspector(self) -> None:
        template = self.template
        if template is None:
            self.side.show_paper_note(False)
            return
        if self._label_pending not in (None, (self.variable_name, self.section_index)):
            self._label_pending = None  # another box: "Etikete göre bul" without a label is gone
        variable = self.current_variable()
        total = len(template.variables)
        sheet = self.canvas.page_mm() if self.canvas.has_page() else (210.0, 297.0)
        read_title = f"Okunan, örnek {self.example}" if self.example else "Okunan"
        if variable is None:
            state = InspectorState(
                "none", "", "Değişken yok" if not total else "Değişken seçilmedi",
                "Eklemek için Ctrl+Shift+N tuşlarına basın." if not total
                else "Soldaki listeden bir değişken seçin.")
        elif self.section_index is None or self.section_index >= len(variable.sections):
            count = len(variable.sections)
            shown = reading.shown_for(self.values.get(variable.key), None, self._minimum())
            state = InspectorState(
                "variable", f"Değişken {self._number_of(variable.name)} / {total}",
                variable.name, f"{count} bölüm" if count else "Henüz kutu yok",
                variable.name, variable.required, read_title=read_title,
                group_key=variable.group_key, firm_name=variable.firm_name,
                shapes=tuple(variable.shapes),
                compare_chars=variable.compare_chars,
                shown=shown if self.values else None, busy=self._busy,
                hint=("Sayfada Kutu çiz (B) ile bu değişkenin kutusunu çizin." if not count
                      else "Bir bölüm seçin ya da sayfada bir kutuya tıklayın."))
        else:
            index = self.section_index
            section = variable.sections[index]
            page = "son sayfa" if section.page == -1 else f"sayfa {section.page}"
            shown = reading.shown_for(self.values.get(variable.key), index, self._minimum())
            state = InspectorState(
                "box", f"Kutu {index + 1} / {len(variable.sections)}", variable.name,
                f"Bölüm {index + 1}, {page}{drawn_on(section.example)}", variable.name,
                variable.required, section.page, section.box_mm, sheet, read_title,
                shown if self.values else None, self._busy, group_key=variable.group_key,
                firm_name=variable.firm_name, shapes=tuple(variable.shapes),
                compare_chars=variable.compare_chars,
                label=self._label_state(section))
        self.side.show_state(state)
        self.side.grouping.show_values(
            template.group_tolerance, template.equivalents, template.strip_suffixes,
            [(v.name, v.strip_suffixes) for v in template.variables],
            template.min_confidence)
        self.side.show_paper_note(needs_paper_check(template))
        self._push_overlay()
        extent = state.box if state.mode == "box" else None
        self.well.set_extent(extent)

    def _sync_actions(self) -> None:
        registry = self._registry()
        if registry is None:
            return
        has = self.template is not None
        page = has and self.canvas.has_page()
        has_variable = self.current_variable() is not None
        has_box = has_variable and self.section_index is not None
        loading = getattr(self.window(), "loading", lambda: False)()  # a job loads
        waiting = self._all_task is not None or loading
        variable_count = len(self.template.variables) if has else 0
        up = down = False
        variable = self.current_variable()
        if variable is not None:  # a section moves in the try order, else the variable does
            if has_box and len(variable.sections) > 1:
                up, down = self.section_index > 0, self.section_index < len(variable.sections) - 1
            else:
                place = [v.name for v in self.template.variables].index(variable.name)
                up, down = place > 0, place < variable_count - 1
        states = {
            "sablonlar.kutu_ciz": page, "sablonlar.izgara": page,
            "sablonlar.dene": page and not waiting,
            "sablonlar.kutu_sil": has_variable, "sablonlar.kutu_cogalt": has_box and page,
            "sablonlar.degisken_ekle": has, "sablonlar.yukari": up, "sablonlar.asagi": down,
            "sablonlar.okumalari_goster": page,
            "sablonlar.sablon_adlandir": has, "sablonlar.sablon_cogalt": has,
            "sablonlar.sablon_sil": has, "sablonlar.sablon_disa": has,
            "sablonlar.sablon_ice": True,
        }
        for action_id, enabled in states.items():
            registry.set_enabled(action_id, enabled)
        self._sync_weak_actions(registry, page and not waiting)
        # Del removes what is chosen: the item says "Değişkeni sil" while only a variable is.
        delete = registry.action("sablonlar.kutu_sil")
        spec = registry.spec("sablonlar.kutu_sil")
        if has_variable and not has_box:
            delete.setText("Değişkeni &sil")
            delete.setToolTip(f"Değişkeni sil (geri alınabilir) ({actions.key_text('Del')})")
        else:
            delete.setText(spec.text)
            delete.setToolTip(actions.tooltip_for(spec))
        # Alt+Up/Down move the chosen section in the try order when a variable has several
        # boxes, else the variable in the list: the items say which (M-38).
        section = (has_box and variable is not None and len(variable.sections) > 1)
        for action_id, word, label in (("sablonlar.yukari", "yukarı", "Bölümü yuka&rı taşı"),
                                       ("sablonlar.asagi", "aşağı", "Bölümü &aşağı taşı")):
            move = registry.action(action_id)
            spec = registry.spec(action_id)
            if section:
                move.setText(label)
                move.setToolTip(f"Bölümü {word} taşı ({actions.key_text(spec.shortcuts[0])})")
            else:
                move.setText(spec.text)
                move.setToolTip(actions.tooltip_for(spec))
        # Only this tab's route: MainWindow and the other tabs own Ctrl+S elsewhere.
        registry.set_enabled_for("app.kaydet", "sablonlar", has)
        self.side.save.setEnabled(has)
        registry.refresh_reasons()  # a try-all started or ended: the reasons read it

    def _sync_status(self) -> None:
        if not self._status:
            return
        s = self._status
        total = len(self._documents())
        has = self.template is not None
        page = has and self.canvas.has_page()
        s["draw"].setVisible(self._drawing and page)  # the mode must not be missed (Ş-2)
        s["draw"].set("", "Kutu çiz açık", ": sayfada sürükleyin, Esc ile çıkın.")
        s["example"].setVisible(page)
        s["example"].set("Örnek ", str(self.example), f" / {total}")
        focused = self.canvas.hasFocus() and self.canvas.selected_item() is not None
        item = self.canvas.selected_item()
        s["box"].setVisible(page and focused)
        s["hint"].setVisible(page and focused)
        s["cursor"].setVisible(page and not focused)
        if item is not None:
            x0, y0, _x1, _y1 = item.spec.box
            s["box"].set("Kutu ", f"x {fmt_mm(x0)}  y {fmt_mm(y0)}", " mm")
        s["hint"].set("Kaydır: ok tuşları ", "0,25 mm", ", Shift ", "1 mm")
        if not s["cursor"].parts:
            s["cursor"].set("İmleç ", "x —  y —", " mm")
        saved = s["saved"]
        saved.setVisible(True)
        if not has:
            saved.set_icon(None, "icon")
            saved.set("Şablon seçilmedi")
        elif self._save_error:
            saved.set_icon("circle-x", "danger")
            saved.set("Şablon kaydedilemedi")
        elif self._dirty:
            saved.set_icon("circle-dashed", "icon")
            saved.set("Şablon henüz kaydedilmedi")
        else:
            saved.set_icon("circle-check", "ok")
            stamp = f" {self._saved_at:%H:%M}" if self._saved_at else ""
            saved.set(f"Şablon kaydedildi{stamp}")
        check = s["check"]
        if self._all_task is not None:
            return
        flagged = sum(flagged_count(v) for v in self.example_values.values()) \
            if len(self.example_values) > 1 else flagged_count(self.values)
        check.set_icon("triangle-alert", "rider-edge")
        check.setVisible(bool(flagged) and page)
        check.set(str(flagged), " okuma kontrol bekliyor")

    def _cursor_moved(self, point) -> None:
        if not self._status:
            return
        part = self._status["cursor"]
        if point is None:
            part.set("İmleç ", "x —  y —", " mm")
        else:
            part.set("İmleç ", f"x {fmt_mm(point[0])}  y {fmt_mm(point[1])}", " mm")
