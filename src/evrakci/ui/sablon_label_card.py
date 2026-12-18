"""The parts of the Şablonlar inspector that belong to label reading: the card "Etikete göre okuma"
(a label section's labels, shared list, value range, strip and sensitive mark) and the dialog
"Biçimler" (the variable's value shapes).

Like the inspector they never edit the template: they show what they are given and report edits
through signals; the screen applies them through its own save and undo path.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from PySide6.QtCore import QSize, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from evrakci.pipeline.templates.shapes import DATE, NUMBER, TEXT, build_shape
from evrakci.ui import theme

NO_LIST = "Yok"  # the combo's first item: no shared list
SHAPE_HINT = ("# rakam, @ harf, * herhangi bir karakter; ardından + bir ya da daha çok, "
              "{3-4} 3 ile 4 arası, {16} tam 16, {3-} 3 ya da daha çok")
SHAPE_KINDS = (("Tam sayı", NUMBER), ("Metin", TEXT), ("Tarih", DATE))
SHAPE_ROWS = 3  # rows the shapes list shows before it scrolls
LABEL_ROWS = 3  # lines the labels field shows before it scrolls


@dataclass
class LabelState:
    """What the label card shows for a label section (or one about to become one)."""

    labels: list[str] = field(default_factory=list)
    shared: str | None = None
    lists: list[str] = field(default_factory=list)  # names of the shared lists there are
    range_mm: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    strip: bool = False
    gap_mm: float = 8.0
    sensitive: bool = False


def _caption(text: str) -> QLabel:
    label = QLabel(text)
    label.setProperty("textRole", "caption")
    label.setProperty("kind", "inspector-value")
    label.setWordWrap(True)
    return label


def _card() -> QFrame:
    card = QFrame()
    card.setProperty("kind", "card")
    return card


def _button(text: str, name: str) -> QPushButton:
    button = QPushButton(text)
    button.setAccessibleName(name)
    button.setAutoDefault(False)
    return button


class LabelsEdit(QPlainTextEdit):
    """One label per line; the edit is reported when the field is left (not at every key)."""

    editingFinished = Signal()  # noqa: N815 (Qt's own name for the same idea)

    def __init__(self) -> None:
        super().__init__()
        self.setTabChangesFocus(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(self.fontMetrics().lineSpacing() * LABEL_ROWS + 14)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(40, super().minimumSizeHint().height())

    def focusOutEvent(self, event) -> None:  # noqa: N802
        super().focusOutEvent(event)
        self.editingFinished.emit()

    def lines(self) -> list[str]:
        return [line.strip() for line in self.toPlainText().splitlines() if line.strip()]


class LabelCard(QWidget):
    """"Etikete göre okuma": shown while a box is read by its label."""

    labels_edited = Signal(list)
    shared_chosen = Signal(object)  # the list's name, or None
    shared_edit_clicked = Signal()
    range_edited = Signal(tuple)  # x0, y0, x1, y1 in mm, from the label
    quick_clicked = Signal(str)  # "right" or "below"
    strip_toggled = Signal(bool)
    gap_edited = Signal(float)
    sensitive_toggled = Signal(bool)

    def __init__(self, make_spin) -> None:
        super().__init__()
        m = theme.manager()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, m.size("s3"), 0, 0)  # the gap to the box card goes with it
        outer.setSpacing(0)
        self.group_label = QLabel("Etikete göre okuma")
        self.group_label.setProperty("kind", "group-label")
        outer.addWidget(self.group_label)
        self.card = _card()
        card = QVBoxLayout(self.card)
        card.setContentsMargins(*(m.size("s4"),) * 4)
        card.setSpacing(m.size("s3"))
        outer.addWidget(self.card)

        self.labels_key = _caption("Etiketler")
        self.labels = LabelsEdit()
        self.labels.setAccessibleName("Etiketler")
        self.labels.setToolTip("Her satıra bir etiket yazın; etiket arama alanında aranır.")
        self.labels_key.setBuddy(self.labels)
        card.addWidget(self.labels_key)
        card.addWidget(self.labels)

        shared = QHBoxLayout()
        shared.setSpacing(m.size("s2"))
        self.shared_key = _caption("Ortak liste")
        self.shared = QComboBox()
        self.shared.setAccessibleName("Ortak liste")
        self.shared.setToolTip("Bu şablonun etiketlerine eklenen ortak etiket listesi")
        self.shared.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.shared.setMinimumContentsLength(6)
        self.shared_key.setBuddy(self.shared)
        self.shared_edit = _button("Düzenle…", "Ortak listeyi düzenle")
        shared.addWidget(self.shared_key)
        shared.addWidget(self.shared, 1)
        shared.addWidget(self.shared_edit)
        card.addLayout(shared)

        self.range_key = _caption("Okunacak aralık (mm)")
        self.range_key.setToolTip("Etiketin sağ kenarından (x) ve satırının üstünden (y) "
                                  "milimetre; eksi değer geri gider.")
        card.addWidget(self.range_key)
        grid = QGridLayout()
        grid.setSpacing(m.size("s2"))
        self.spins = [make_spin(label) for label in (
            "Aralık sol kenarı (mm)", "Aralık üst kenarı (mm)",
            "Aralık sağ kenarı (mm)", "Aralık alt kenarı (mm)")]
        for column, spin in enumerate(self.spins):
            grid.addWidget(spin, 0, column)
            grid.setColumnStretch(column, 1)
        self.range_key.setBuddy(self.spins[0])
        card.addLayout(grid)
        quick = QHBoxLayout()
        quick.setSpacing(m.size("s2"))
        self.right = _button("Sağında", "Aralığı etiketin sağına koy")
        self.right.setToolTip("Etiketin satırının devamı, 80 mm")
        self.below = _button("Altında", "Aralığı etiketin altına koy")
        self.below.setToolTip("Etiketin altındaki satır")
        quick.addWidget(self.right)
        quick.addWidget(self.below)
        quick.addStretch(1)
        card.addLayout(quick)

        self.strip = QCheckBox("Yalnızca şerit oku")
        self.strip.setAccessibleName("Yalnızca şerit oku")
        self.strip.setToolTip("Yalnızca etiketin satırı boyunca dar bir şerit okunur.")
        gap = QHBoxLayout()
        gap.setSpacing(m.size("s2"))
        self.gap_key = _caption("Boşluk (mm)")
        self.gap = make_spin("Boşluk (mm)")
        self.gap.setRange(0.5, 1000.0)
        self.gap.setFixedWidth(72)
        self.gap_key.setBuddy(self.gap)
        gap.addWidget(self.strip, 1)
        gap.addWidget(self.gap_key)
        gap.addWidget(self.gap)
        card.addLayout(gap)
        self.sensitive = QCheckBox("Hassas alan")
        self.sensitive.setAccessibleName("Hassas alan")
        self.sensitive.setToolTip("Bu alan dışa aktarılan PDF'nin aranabilir metninde yer almaz.")
        card.addWidget(self.sensitive)

        self.labels.editingFinished.connect(lambda: self.labels_edited.emit(self.labels.lines()))
        self.shared.activated.connect(self._shared_activated)
        self.shared_edit.clicked.connect(self.shared_edit_clicked)
        for spin in self.spins:
            spin.valueChanged.connect(self._range_changed)
        self.right.clicked.connect(lambda: self.quick_clicked.emit("right"))
        self.below.clicked.connect(lambda: self.quick_clicked.emit("below"))
        self.strip.toggled.connect(self.strip_toggled)
        self.gap.valueChanged.connect(lambda value: self.gap_edited.emit(round(value, 2)))
        self.sensitive.toggled.connect(self.sensitive_toggled)

    def tab_chain(self) -> list[QWidget]:
        return [self.labels, self.shared, self.shared_edit, *self.spins, self.right, self.below,
                self.strip, self.gap, self.sensitive]

    def _shared_activated(self, row: int) -> None:
        self.shared_chosen.emit(None if row <= 0 else self.shared.itemText(row))

    def _range_changed(self, _value: float) -> None:
        x0, y0, x1, y1 = (round(spin.value(), 2) for spin in self.spins)
        self.range_edited.emit((x0, y0, x1, y1))

    def show_state(self, state: LabelState) -> None:
        """Show the section's settings without reporting an edit."""
        widgets = (self.labels, self.shared, self.strip, self.gap, self.sensitive, *self.spins)
        for widget in widgets:
            widget.blockSignals(True)
        if not self.labels.hasFocus():  # never over what is being typed
            self.labels.setPlainText("\n".join(state.labels))
        self.shared.clear()
        self.shared.addItem(NO_LIST)
        names = list(state.lists)
        if state.shared is not None and state.shared not in names:
            names.append(state.shared)  # a list the file names but the store lacks: still shown
        self.shared.addItems(names)
        self.shared.setCurrentIndex(names.index(state.shared) + 1 if state.shared is not None
                                    else 0)
        for spin, value in zip(self.spins, state.range_mm, strict=True):
            spin.setValue(round(value, 2))
        self.strip.setChecked(state.strip)
        self.gap.setValue(state.gap_mm)
        self.gap.setEnabled(True)
        self.sensitive.setChecked(state.sensitive)
        for widget in widgets:
            widget.blockSignals(False)


class ShapesDialog(QDialog):
    """"Biçimler": the variable's value shapes with a one-line hint (a dialog like "Gruplama…":
    the inspector's cards already fill the panel at 1366 x 768)."""

    shape_added = Signal(str)
    shape_removed = Signal(int)
    compare_changed = Signal(int)  # compare only this many first characters (0: all)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        m = theme.manager()
        self.setWindowTitle("Biçimler")
        self.setAccessibleName("Biçimler")
        card = QVBoxLayout(self)
        card.setContentsMargins(*(m.size("s6"),) * 4)
        card.setSpacing(m.size("s3"))
        self.setMinimumWidth(m.size("s8") * 12)
        self.title = QLabel()
        self.title.setProperty("textRole", "page")
        self.title.setWordWrap(True)
        card.addWidget(self.title)
        self.list = QListWidget()
        self.list.setAccessibleName("Biçimler")
        self.list.setUniformItemSizes(True)
        self.list.setFixedHeight(m.size("row-h") * SHAPE_ROWS)
        card.addWidget(self.list)
        entry = QHBoxLayout()
        entry.setSpacing(m.size("s2"))
        self.entry = QLineEdit()
        self.entry.setPlaceholderText("Örn. ####")
        self.entry.setAccessibleName("Yeni biçim")
        self.add = _button("Ekle", "Biçim ekle")
        self.remove = _button("Kaldır", "Seçili biçimi kaldır")
        self.remove.setEnabled(False)
        entry.addWidget(self.entry, 1)
        entry.addWidget(self.add)
        entry.addWidget(self.remove)
        card.addLayout(entry)
        # or a rule from a kind and a length: "Tam sayı, 3 ile 4" is #{3-4}
        rule = QHBoxLayout()
        rule.setSpacing(m.size("s2"))
        self.kind = QComboBox()
        self.kind.setAccessibleName("Değer türü")
        for text, kind in SHAPE_KINDS:
            self.kind.addItem(text, kind)
        self.least = self._length("En az", "En az kaç rakam ya da karakter (0: sınırsız)")
        self.most = self._length("En çok", "En çok kaç rakam ya da karakter (0: sınırsız)")
        self.build = _button("Kural ekle", "Türden ve uzunluktan biçim ekle")
        rule.addWidget(self.kind, 1)
        rule.addWidget(self.least)
        rule.addWidget(self.most)
        rule.addWidget(self.build)
        card.addLayout(rule)
        self.compare = QSpinBox()
        self.compare.setRange(0, 999)
        self.compare.setPrefix("Gruplarken ilk ")
        self.compare.setSuffix(" karakteri karşılaştır")
        self.compare.setSpecialValueText("Gruplarken değerin tümünü karşılaştır")
        self.compare.setAccessibleName("Karşılaştırılacak ilk karakter sayısı")
        self.compare.setToolTip("Mersis No'da ilk 11 rakam firmayı, kalanı şubeyi gösterir: "
                                "11 yazılırsa şubeler aynı firma sayılır. 0: tümü.")
        card.addWidget(self.compare)
        self.hint = QLabel(SHAPE_HINT)
        self.hint.setWordWrap(True)
        self.hint.setProperty("textRole", "secondary")
        card.addWidget(self.hint)
        self.error = QLabel()
        self.error.setWordWrap(True)
        self.error.setProperty("state", "bad")
        self.error.setAccessibleName("Biçim hatası")
        self.error.hide()
        card.addWidget(self.error)
        close_row = QHBoxLayout()
        close_row.addStretch(1)
        self.close_button = QPushButton("Kapat")
        self.close_button.setDefault(False)
        self.close_button.setAutoDefault(False)
        self.close_button.clicked.connect(self.accept)
        close_row.addWidget(self.close_button)
        card.addLayout(close_row)

        self.kind.currentIndexChanged.connect(self._kind_changed)
        self.build.clicked.connect(self._build)
        self.compare.editingFinished.connect(
            lambda: self.compare_changed.emit(self.compare.value()))
        self.add.clicked.connect(self._add)
        self.entry.returnPressed.connect(self._add)
        self.entry.textEdited.connect(lambda _t: self.set_error(""))
        self.remove.clicked.connect(self._remove)
        self.list.itemSelectionChanged.connect(
            lambda: self.remove.setEnabled(bool(self.list.selectedItems())))

    def show_shapes(self, name: str, shapes: list[str], compare: int = 0) -> None:
        """Show the variable's shapes without reporting an edit."""
        self.compare.blockSignals(True)
        self.compare.setValue(compare)
        self.compare.blockSignals(False)
        self.title.setText(f"Biçimler: {name}" if name else "Biçimler")
        chosen = self.list.currentRow()
        self.list.clear()
        self.list.addItems(shapes)
        if 0 <= chosen < self.list.count():
            self.list.setCurrentRow(chosen)
        self.remove.setEnabled(bool(self.list.selectedItems()))

    @staticmethod
    def _length(prefix: str, name: str) -> QSpinBox:
        box = QSpinBox()
        box.setRange(0, 999)
        box.setPrefix(prefix + " ")
        box.setSpecialValueText(prefix + ": sınırsız")
        box.setAccessibleName(name)
        return box

    def _kind_changed(self) -> None:
        dated = self.kind.currentData() == DATE
        self.least.setEnabled(not dated)
        self.most.setEnabled(not dated)

    def _build(self) -> None:
        least, most = self.least.value() or None, self.most.value() or None
        if least is not None and most is not None and most < least:
            self.set_error("En çok, en azdan küçük olamaz.")
            return
        self.shape_added.emit(build_shape(self.kind.currentData(), least, most))

    def _add(self) -> None:
        self.shape_added.emit(self.entry.text())

    def _remove(self) -> None:
        row = self.list.currentRow()
        if row >= 0:
            self.shape_removed.emit(row)

    def set_error(self, text: str) -> None:
        self.error.setText(text)
        self.error.setVisible(bool(text))

    def clear_entry(self) -> None:
        self.entry.clear()


__all__ = ["LabelCard", "LabelState", "LabelsEdit", "NO_LIST", "SHAPE_HINT", "ShapesDialog"]
