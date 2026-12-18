"""Label reading in Şablonlar: "Etikete göre bul", the label card's fields, the shared label
list dialog, value shapes, "Firma adı", the suffix list and "Ekleri kaldır".

A mixin of `SablonScreen` (it uses the screen's template, `_edit`, store and inspector). Every
change is one `_edit`, so it is saved at once and is one undo step; what the screen cannot apply
comes back as the template's own Turkish sentence at the field it was typed in.
"""

from __future__ import annotations

import dataclasses

from evrakci.pipeline.render import DPI
from evrakci.pipeline.templates.locate import quick_range
from evrakci.pipeline.templates.model import (
    DEFAULT_GAP_MM,
    Anchor,
    Section,
    Template,
    TemplateError,
)
from evrakci.ui.sablon_canvas import Overlay
from evrakci.ui.sablon_label_card import LabelState
from evrakci.ui.sablon_label_list_dialog import LabelListDialog

MM = 25.4


def _mm(box) -> tuple[float, float, float, float]:
    return tuple(round(v / DPI * MM, 2) for v in box)


class LabelOptions:
    # -- what is shown --------------------------------------------------------------------------
    def _chosen_section(self) -> Section | None:
        variable = self.current_variable()
        if variable is None or self.section_index is None \
                or self.section_index >= len(variable.sections):
            return None
        return variable.sections[self.section_index]

    def _finding(self, section_number: int):
        """Where the chosen section found its label on the example shown (None: not read, or
        not found)."""
        variable = self.current_variable()
        if variable is None or not self.example:
            return None
        return next((f for f in self.findings.get(self.example, [])
                     if f.key == variable.key and f.section == section_number
                     and f.page == self.page_number), None)

    def _list_names(self) -> list[str]:
        try:
            return [item.name for item in self.store.label_lists().all()]
        except TemplateError:
            return []

    def _quick(self, kind: str, section: Section) -> tuple[float, float, float, float]:
        """Sağında / Altında from the label as it was measured on the example (the CLI has no
        page to measure and assumes the label sits at the left edge of the search area)."""
        finding = self._finding(self.section_index)
        label = finding.label if finding is not None else None
        return quick_range(kind, section.box_mm, label, DPI)

    def _label_state(self, section: Section) -> LabelState | None:
        """The label card's content: the section's anchor, or an empty one while the check box
        is on but no label was typed yet."""
        anchor = section.anchor
        pending = self._label_pending == (self.variable_name, self.section_index)
        if anchor is None and not pending:
            return None
        if anchor is None:
            return LabelState([], None, self._list_names(), self._quick("right", section))
        return LabelState(list(anchor.labels), anchor.shared, self._list_names(),
                          anchor.range_mm, anchor.strip, anchor.gap_mm, section.sensitive)

    def _push_overlay(self) -> None:
        """Outline the found label and draw the range of the chosen label section; a label
        that was not found shows its problem text where the region would be."""
        overlay = None
        section = self._chosen_section()
        if section is not None and section.anchor is not None and self.example \
                and self._page_matches(section.page):
            finding = self._finding(self.section_index)
            problem = ""
            value = self.values.get(self.current_variable().key)
            if value is not None:
                problem = next((r.problem or "" for r in value.readings
                                if r.section == self.section_index), "")
            if finding is not None or problem:
                overlay = Overlay(
                    section.box_mm,
                    _mm(finding.label) if finding is not None and finding.label else None,
                    _mm(finding.region) if finding is not None and finding.region else None,
                    problem)
        self.canvas.set_overlay(overlay)

    # -- roles and value options of the variable ------------------------------------------------
    def _firm_name_toggled(self, value: bool) -> None:
        name = self.variable_name
        if name and not self._edit("Firma adı", lambda t: t.set_firm_name(name, value)):
            self._sync_inspector()  # refused (it is the key): the box goes back

    def _strip_suffixes_toggled(self, name: str, value: bool) -> None:
        if self.template is not None:
            self._edit("Ekleri kaldır", lambda t: t.set_strip_suffixes(name, value))

    def _suffix_added(self, text: str) -> None:
        if self.template is None:
            return
        if self._edit("Kaldırılacak ek ekle", lambda t: t.add_suffix(text)):
            self.side.grouping.clear_suffix()
        else:
            self._grouping_error()

    def _suffix_removed(self, index: int) -> None:
        if self.template is not None \
                and not self._edit("Kaldırılacak eki kaldır", lambda t: t.remove_suffix(index)):
            self._grouping_error()

    def _shape_error(self) -> None:
        """A refused shape is said in the shapes card, not in the list's message line."""
        self.side.shapes.set_error(self.message.text())
        self.message.setText("")

    def _shape_added(self, mask: str) -> None:
        name = self.variable_name
        if not name:
            return
        if self._edit("Biçim ekle", lambda t: t.add_shape(name, mask)):
            self.side.shapes.clear_entry()
            self.side.shapes.set_error("")
        else:
            self._shape_error()

    def _compare_changed(self, count: int) -> None:
        name = self.variable_name
        if name and self.template is not None \
                and self.template.variable(name).compare_chars != count:
            self._edit("Karşılaştırma", lambda t: t.set_compare_chars(name, count))

    def _shape_removed(self, index: int) -> None:
        name = self.variable_name
        if name and not self._edit("Biçimi kaldır", lambda t: t.remove_shape(name, index)):
            self._shape_error()

    # -- "Etikete göre bul" ----------------------------------------------------------------------
    def _label_mode_toggled(self, on: bool) -> None:
        section = self._chosen_section()
        if section is None:
            return
        name, index = self.variable_name, self.section_index
        if on:
            if section.anchor is None:  # nothing to save before the first label is typed
                self._label_pending = (name, index)
            self._sync_inspector()
            return
        self._label_pending = None
        if section.anchor is None:
            self._sync_inspector()
            return

        def change(t: Template) -> None:
            sections = t.variable(name).sections
            sections[index] = dataclasses.replace(sections[index], anchor=None, sensitive=False)

        self._edit("Etikete göre bul", change)
        self._sync_inspector()

    def _anchor_edit(self, text: str, merge_key: str | None = None, **fields) -> bool:
        """Change fields of the chosen section's anchor (making it a label section when it is
        not one yet) as one undo step."""
        section = self._chosen_section()
        if section is None:
            return False
        name, index = self.variable_name, self.section_index
        sensitive = fields.pop("sensitive", None)
        merge = abs(hash((merge_key, name, index))) % (2**31 - 1) if merge_key else -1

        def change(t: Template) -> None:
            sections = t.variable(name).sections
            old = sections[index]
            base = old.anchor
            values = {
                "labels": list(base.labels) if base else [],
                "shared": base.shared if base else None,
                "range_mm": base.range_mm if base else self._quick("right", old),
                "strip": base.strip if base else False,
                "gap_mm": base.gap_mm if base else DEFAULT_GAP_MM,
            }
            values.update(fields)
            sections[index] = dataclasses.replace(
                old, anchor=Anchor(**values),
                sensitive=old.sensitive if sensitive is None else sensitive)

        done = self._edit(text, change, merge=merge)
        if done:
            self._label_pending = None
        self._sync_inspector()
        return done

    def _labels_edited(self, labels: list) -> None:
        section = self._chosen_section()
        if section is None:
            return
        if section.anchor is not None and list(section.anchor.labels) == [str(x) for x in labels]:
            return  # nothing changed: no step
        if section.anchor is None and not labels:
            return
        self._anchor_edit("Etiketler", labels=[str(x) for x in labels])

    def _shared_chosen(self, shared) -> None:
        section = self._chosen_section()
        if section is not None and (section.anchor.shared if section.anchor else None) != shared:
            self._anchor_edit("Ortak liste", shared=shared)
        else:
            self._sync_inspector()

    def _range_edited(self, value: tuple) -> None:
        section = self._chosen_section()
        if section is None or (section.anchor is not None
                               and tuple(section.anchor.range_mm) == tuple(value)):
            return
        self._anchor_edit("Okunacak aralık", "range", range_mm=tuple(value))

    def _quick_clicked(self, kind: str) -> None:
        section = self._chosen_section()
        if section is not None:
            self._anchor_edit("Okunacak aralık", range_mm=self._quick(kind, section))

    def _strip_toggled(self, value: bool) -> None:
        section = self._chosen_section()
        if section is not None and (section.anchor.strip if section.anchor else False) != value:
            self._anchor_edit("Yalnızca şerit oku", strip=value)

    def _gap_edited(self, value: float) -> None:
        section = self._chosen_section()
        if section is not None and section.anchor is not None \
                and abs(section.anchor.gap_mm - value) > 1e-6:
            self._anchor_edit("Boşluk", "gap", gap_mm=value)

    def _sensitive_toggled(self, value: bool) -> None:
        section = self._chosen_section()
        if section is not None and section.sensitive != value:
            self._anchor_edit("Hassas alan", sensitive=value)

    # -- the shared list dialog -------------------------------------------------------------------
    def _shared_name(self) -> str | None:
        section = self._chosen_section()
        return section.anchor.shared if section is not None and section.anchor else None

    def _open_label_list(self) -> None:
        """"Düzenle…": the list the card shows, or a form for a new one when there is none."""
        dialog: LabelListDialog = self.label_dialog
        name = self.side.label.shared.currentText()
        try:
            item = self.store.label_lists().get(name) if self.side.label.shared.currentIndex() \
                else None
            self._dialog_list = item.name if item is not None else None
        except TemplateError as error:
            item = None
            dialog.set_error(str(error))
        else:
            dialog.set_error("")
        dialog.show_list(item)
        dialog.exec()
        self.side.label.shared_edit.setFocus()

    def _list_changed(self, action) -> None:
        """Apply an edit of the shared list store; the dialog says what went wrong."""
        dialog = self.label_dialog
        try:
            item = action(self.store.label_lists())
        except TemplateError as error:
            dialog.set_error(str(error))
            return
        self._dialog_list = item.name
        dialog.clear_entry()
        dialog.show_list(item)
        self._read_timer.start()  # the labels that are searched for changed
        self._sync_inspector()

    def _list_created(self, name: str, kind: str) -> None:
        def create(lists):
            return lists.create(name, kind)

        self._list_changed(create)
        try:
            item = self.store.label_lists().get(name)
        except TemplateError:  # the dialog already says why
            item = None
        if item is not None and not self.label_dialog.error.isVisibleTo(self.label_dialog):
            self._anchor_edit("Ortak liste", shared=item.name)  # the new list is the section's

    def _variant_added(self, text: str) -> None:
        name = self._dialog_list
        if name is not None:
            self._list_changed(lambda lists: lists.add(name, text))

    def _variant_removed(self, text: str) -> None:
        name = self._dialog_list
        if name is not None:
            self._list_changed(lambda lists: lists.remove(name, text))
