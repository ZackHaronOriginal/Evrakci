"""The grouping settings of a template in Şablonlar: "Benzerlik payı", "Güven eşiği",
"Eşdeğer ifadeler" and "Kaldırılacak ekler".

They live in a small dialog opened from the inspector (the inspector's cards already fill the
panel at 1366 x 768). Like the inspector this dialog never edits the template: it shows what it
is given and reports edits through signals; the screen applies them through the template's
methods and its own save and undo path, and shows the result back with `show_values`.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSpinBox,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from evrakci.pipeline.templates.model import MAX_GROUP_TOLERANCE
from evrakci.ui import theme

LIST_ROWS = 4  # rows the equivalents list shows before it scrolls
SUFFIX_ROWS = 3  # rows the suffix list shows before it scrolls


class GroupingDialog(QDialog):
    tolerance_edited = Signal(int)
    confidence_edited = Signal(float)  # the template's min_confidence, 0.01 to 1
    equivalent_added = Signal(str, str)  # find, replace
    equivalent_removed = Signal(int)  # index in the template's list
    suffix_added = Signal(str)
    suffix_removed = Signal(int)  # index in the template's list
    strip_suffixes_toggled = Signal(str, bool)  # variable, "Ekleri kaldır"

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        m = theme.manager()
        self.setWindowTitle("Gruplama ayarları")
        self.setAccessibleName("Gruplama ayarları")
        card = QVBoxLayout(self)
        card.setContentsMargins(*(m.size("s6"),) * 4)
        card.setSpacing(m.size("s3"))
        self.setMinimumWidth(m.size("s8") * 12)

        tolerance = QHBoxLayout()
        tolerance.setSpacing(m.size("s2"))
        self.tolerance_key = QLabel("Benzerlik payı")
        self.tolerance_key.setProperty("textRole", "caption")
        self.tolerance_key.setProperty("kind", "inspector-value")
        self.tolerance_key.setWordWrap(True)
        self.tolerance = QSpinBox()
        self.tolerance.setRange(0, MAX_GROUP_TOLERANCE)
        self.tolerance.setKeyboardTracking(False)
        self.tolerance.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.tolerance.setAccessibleName("Benzerlik payı")
        self.tolerance.setToolTip("Anahtar değerler en çok bu kadar karakter farklıysa aynı "
                                  "sayılır (yanlış okuma olabilir) ve işaretlenir.")
        self.tolerance.setFixedWidth(64)
        self.tolerance_key.setBuddy(self.tolerance)
        tolerance.addWidget(self.tolerance_key, 1)
        tolerance.addWidget(self.tolerance)
        card.addLayout(tolerance)

        confidence = QHBoxLayout()
        confidence.setSpacing(m.size("s2"))
        self.confidence_key = QLabel("Güven eşiği")
        self.confidence_key.setProperty("textRole", "caption")
        self.confidence_key.setProperty("kind", "inspector-value")
        self.confidence_key.setWordWrap(True)
        self.confidence = QSpinBox()
        self.confidence.setRange(1, 100)
        self.confidence.setSuffix(" %")
        self.confidence.setKeyboardTracking(False)
        self.confidence.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.confidence.setAccessibleName("Güven eşiği")
        self.confidence.setToolTip("Okuma güveni bunun altında kalan değerler kontrol için "
                                   "işaretlenir.")
        self.confidence.setFixedWidth(64)
        self.confidence_key.setBuddy(self.confidence)
        confidence.addWidget(self.confidence_key, 1)
        confidence.addWidget(self.confidence)
        card.addLayout(confidence)

        self.list_key = QLabel("Eşdeğer ifadeler")
        self.list_key.setProperty("textRole", "caption")
        self.list_key.setProperty("kind", "inspector-value")
        card.addWidget(self.list_key)
        self.list = QTreeWidget()
        self.list.setColumnCount(2)
        self.list.setHeaderLabels(["Bul", "Yerine"])
        self.list.setRootIsDecorated(False)
        self.list.setUniformRowHeights(True)
        self.list.setAccessibleName("Eşdeğer ifadeler")
        self.list.setToolTip("Karşılaştırmadan önce uygulanır; saklanan değer değişmez.")
        self.list_key.setBuddy(self.list)
        self.list.setFixedHeight(m.size("row-h") * (LIST_ROWS + 1))
        card.addWidget(self.list)

        entry = QHBoxLayout()
        entry.setSpacing(m.size("s2"))
        self.find = QLineEdit()
        self.find.setPlaceholderText("Bul")
        self.find.setAccessibleName("Aranacak ifade")
        self.replace = QLineEdit()
        self.replace.setPlaceholderText("Yerine")
        self.replace.setAccessibleName("Yerine yazılacak ifade")
        entry.addWidget(self.find, 1)
        entry.addWidget(self.replace, 1)
        card.addLayout(entry)
        buttons = QHBoxLayout()
        buttons.setSpacing(m.size("s2"))
        self.add = QPushButton("Ekle")
        self.add.setAccessibleName("Eşdeğer ifade ekle")
        self.remove = QPushButton("Kaldır")
        self.remove.setAccessibleName("Seçili eşdeğer ifadeyi kaldır")
        self.remove.setEnabled(False)
        buttons.addWidget(self.add)
        buttons.addWidget(self.remove)
        buttons.addStretch(1)
        card.addLayout(buttons)
        self.suffix_key = QLabel("Kaldırılacak ekler")
        self.suffix_key.setProperty("textRole", "caption")
        self.suffix_key.setProperty("kind", "inspector-value")
        card.addWidget(self.suffix_key)
        self.suffixes = QListWidget()
        self.suffixes.setUniformItemSizes(True)
        self.suffixes.setAccessibleName("Kaldırılacak ekler")
        self.suffixes.setToolTip("Değerin sonundan çıkarılır; yalnızca \"Ekleri kaldır\" "
                                 "işaretli değişkenlerde.")
        self.suffix_key.setBuddy(self.suffixes)
        self.suffixes.setFixedHeight(m.size("row-h") * SUFFIX_ROWS)
        card.addWidget(self.suffixes)
        suffix_entry = QHBoxLayout()
        suffix_entry.setSpacing(m.size("s2"))
        self.suffix = QLineEdit()
        self.suffix.setPlaceholderText("Ek")
        self.suffix.setAccessibleName("Kaldırılacak ek")
        self.suffix_add = QPushButton("Ekle")
        self.suffix_add.setAccessibleName("Kaldırılacak ek ekle")
        self.suffix_add.setAutoDefault(False)
        self.suffix_remove = QPushButton("Kaldır")
        self.suffix_remove.setAccessibleName("Seçili eki kaldır")
        self.suffix_remove.setAutoDefault(False)
        self.suffix_remove.setEnabled(False)
        suffix_entry.addWidget(self.suffix, 1)
        suffix_entry.addWidget(self.suffix_add)
        suffix_entry.addWidget(self.suffix_remove)
        card.addLayout(suffix_entry)
        self.variables_key = QLabel("Ekleri kaldır")
        self.variables_key.setProperty("textRole", "caption")
        self.variables_key.setProperty("kind", "inspector-value")
        card.addWidget(self.variables_key)
        self.variables = QListWidget()
        self.variables.setUniformItemSizes(True)
        self.variables.setAccessibleName("Ekleri kaldır")
        self.variables.setToolTip("İşaretli değişkenlerin değerinin sonundan yukarıdaki ekler "
                                  "çıkarılır. Firma adı olan bir değişkende dosya adından "
                                  "şirket türü (A.Ş., LTD. ŞTİ. gibi) ve şube de çıkarılır; "
                                  "saklanan değer tam kalır.")
        self.variables_key.setBuddy(self.variables)
        self.variables.setFixedHeight(m.size("row-h") * SUFFIX_ROWS)
        card.addWidget(self.variables)
        self.error = QLabel()
        self.error.setWordWrap(True)
        self.error.setProperty("state", "bad")
        self.error.setAccessibleName("Gruplama ayarları hatası")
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
        self.find.textEdited.connect(lambda _t: self.set_error(""))
        self.replace.textEdited.connect(lambda _t: self.set_error(""))
        self.suffix.textEdited.connect(lambda _t: self.set_error(""))

        self.tolerance.valueChanged.connect(self.tolerance_edited)
        self.confidence.valueChanged.connect(
            lambda percent: self.confidence_edited.emit(percent / 100))
        self.add.setAutoDefault(False)
        self.remove.setAutoDefault(False)
        self.add.clicked.connect(self._add)
        self.find.returnPressed.connect(self._add)
        self.replace.returnPressed.connect(self._add)
        self.remove.clicked.connect(self._remove)
        self.list.itemSelectionChanged.connect(
            lambda: self.remove.setEnabled(bool(self.list.selectedItems())))
        self.variables.itemChanged.connect(
            lambda item: self.strip_suffixes_toggled.emit(
                item.text(), item.checkState() == Qt.CheckState.Checked))
        self.suffix_add.clicked.connect(self._add_suffix)
        self.suffix.returnPressed.connect(self._add_suffix)
        self.suffix_remove.clicked.connect(self._remove_suffix)
        self.suffixes.itemSelectionChanged.connect(
            lambda: self.suffix_remove.setEnabled(bool(self.suffixes.selectedItems())))

    def show_values(self, tolerance: int, equivalents: list[tuple[str, str]],
                    suffixes: list[str] | None = None,
                    variables: list[tuple[str, bool]] | None = None,
                    confidence: float | None = None) -> None:
        """Show the template's settings without reporting an edit; the typing fields stay."""
        self.tolerance.blockSignals(True)
        self.tolerance.setValue(tolerance)
        self.tolerance.blockSignals(False)
        if confidence is not None:
            self.confidence.blockSignals(True)
            self.confidence.setValue(round(confidence * 100))
            self.confidence.blockSignals(False)
        chosen = self.list.indexOfTopLevelItem(self.list.currentItem()) \
            if self.list.currentItem() is not None else -1
        self.list.clear()
        for find, replace in equivalents:
            item = QTreeWidgetItem([find, replace or "—"])
            item.setToolTip(1, "Boş: bu ifade silinir" if not replace else "")
            self.list.addTopLevelItem(item)
        if 0 <= chosen < self.list.topLevelItemCount():
            self.list.setCurrentItem(self.list.topLevelItem(chosen))
        self.remove.setEnabled(bool(self.list.selectedItems()))
        if suffixes is not None:
            chosen = self.suffixes.currentRow()
            self.suffixes.clear()
            self.suffixes.addItems(suffixes)
            if 0 <= chosen < self.suffixes.count():
                self.suffixes.setCurrentRow(chosen)
            self.suffix_remove.setEnabled(bool(self.suffixes.selectedItems()))
        if variables is not None:
            self.variables.blockSignals(True)
            chosen = self.variables.currentRow()
            self.variables.clear()
            for name, on in variables:
                item = QListWidgetItem(name)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
                self.variables.addItem(item)
            if 0 <= chosen < self.variables.count():
                self.variables.setCurrentRow(chosen)
            self.variables.blockSignals(False)

    def _add_suffix(self) -> None:
        self.suffix_added.emit(self.suffix.text())

    def _remove_suffix(self) -> None:
        row = self.suffixes.currentRow()
        if row >= 0:
            self.suffix_removed.emit(row)

    def _add(self) -> None:
        self.equivalent_added.emit(self.find.text(), self.replace.text())

    def set_error(self, text: str) -> None:
        """The message in the dialog (what is wrong and how to mend it); gone at the next key."""
        self.error.setText(text)
        self.error.setVisible(bool(text))

    def clear_entry(self) -> None:
        self.find.clear()
        self.replace.clear()

    def clear_suffix(self) -> None:
        self.suffix.clear()

    def _remove(self) -> None:
        item = self.list.currentItem()
        if item is not None:
            self.equivalent_removed.emit(self.list.indexOfTopLevelItem(item))
