"""A shared label list ("Ortak liste") of Şablonlar: its variants, and a new list when there is none
yet. Opened by the "Düzenle…" button next to "Ortak liste", like "Gruplama…".

The shared lists live in their own file next to the templates, not in a template. Like the other
dialogs this one never edits anything: it shows the list it is given (`show_list`) and reports
edits through signals; the screen applies them to the store and shows the result back.
"""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from evrakci.pipeline.templates.label_lists import LabelList
from evrakci.ui import theme

LIST_ROWS = 5  # rows the variants list shows before it scrolls


class LabelListDialog(QDialog):
    list_created = Signal(str, str)  # name, kind
    variant_added = Signal(str)
    variant_removed = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        m = theme.manager()
        self.setWindowTitle("Ortak etiket listesi")
        self.setAccessibleName("Ortak etiket listesi")
        card = QVBoxLayout(self)
        card.setContentsMargins(*(m.size("s6"),) * 4)
        card.setSpacing(m.size("s3"))
        self.setMinimumWidth(m.size("s8") * 12)

        # a new list: shown while there is none chosen
        self.new_box = QWidget()
        new = QVBoxLayout(self.new_box)
        new.setContentsMargins(0, 0, 0, 0)
        new.setSpacing(m.size("s2"))
        self.new_note = QLabel("Ortak liste seçilmedi; yeni bir liste oluşturursanız aynı "
                               "alanın etiketleri tüm şablonlarda tek yerden yönetilir.")
        self.new_note.setWordWrap(True)
        new.addWidget(self.new_note)
        self.name = QLineEdit()
        self.name.setPlaceholderText("Liste adı")
        self.name.setAccessibleName("Yeni listenin adı")
        self.kind = QLineEdit()
        self.kind.setPlaceholderText("Alan türü (isteğe bağlı)")
        self.kind.setAccessibleName("Yeni listenin alan türü")
        new.addWidget(self.name)
        new.addWidget(self.kind)
        create_row = QHBoxLayout()
        self.create = QPushButton("Oluştur")
        self.create.setAccessibleName("Listeyi oluştur")
        self.create.setAutoDefault(False)
        create_row.addWidget(self.create)
        create_row.addStretch(1)
        new.addLayout(create_row)
        card.addWidget(self.new_box)

        # the chosen list
        self.edit_box = QWidget()
        edit = QVBoxLayout(self.edit_box)
        edit.setContentsMargins(0, 0, 0, 0)
        edit.setSpacing(m.size("s2"))
        self.title = QLabel()
        self.title.setProperty("textRole", "page")
        self.title.setWordWrap(True)
        edit.addWidget(self.title)
        self.list_key = QLabel("Etiketler")
        self.list_key.setProperty("textRole", "caption")
        self.list_key.setProperty("kind", "inspector-value")
        edit.addWidget(self.list_key)
        self.list = QListWidget()
        self.list.setAccessibleName("Listedeki etiketler")
        self.list.setUniformItemSizes(True)
        self.list.setFixedHeight(m.size("row-h") * LIST_ROWS)
        self.list_key.setBuddy(self.list)
        edit.addWidget(self.list)
        entry = QHBoxLayout()
        entry.setSpacing(m.size("s2"))
        self.entry = QLineEdit()
        self.entry.setPlaceholderText("Etiket")
        self.entry.setAccessibleName("Eklenecek etiket")
        self.add = QPushButton("Ekle")
        self.add.setAccessibleName("Etiket ekle")
        self.add.setAutoDefault(False)
        self.remove = QPushButton("Kaldır")
        self.remove.setAccessibleName("Seçili etiketi kaldır")
        self.remove.setAutoDefault(False)
        self.remove.setEnabled(False)
        entry.addWidget(self.entry, 1)
        entry.addWidget(self.add)
        entry.addWidget(self.remove)
        edit.addLayout(entry)
        card.addWidget(self.edit_box)

        self.error = QLabel()
        self.error.setWordWrap(True)
        self.error.setProperty("state", "bad")
        self.error.setAccessibleName("Ortak liste hatası")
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

        for field in (self.name, self.kind, self.entry):
            field.textEdited.connect(lambda _t: self.set_error(""))
        self.create.clicked.connect(self._create)
        self.name.returnPressed.connect(self._create)
        self.kind.returnPressed.connect(self._create)
        self.add.clicked.connect(self._add)
        self.entry.returnPressed.connect(self._add)
        self.remove.clicked.connect(self._remove)
        self.list.itemSelectionChanged.connect(
            lambda: self.remove.setEnabled(bool(self.list.selectedItems())))
        self.show_list(None)

    def show_list(self, item: LabelList | None) -> None:
        """Show the list (its variants), or the form for a new one when there is none."""
        self.new_box.setVisible(item is None)
        self.edit_box.setVisible(item is not None)
        if item is None:
            return
        self.title.setText(item.name + (f" · {item.kind}" if item.kind else ""))
        self.setWindowTitle(f"Ortak etiket listesi: {item.name}")
        chosen = self.list.currentRow()
        self.list.clear()
        self.list.addItems(item.variants)
        if 0 <= chosen < self.list.count():
            self.list.setCurrentRow(chosen)
        self.remove.setEnabled(bool(self.list.selectedItems()))

    def set_error(self, text: str) -> None:
        """The message in the dialog; gone at the next key."""
        self.error.setText(text)
        self.error.setVisible(bool(text))

    def clear_entry(self) -> None:
        self.entry.clear()
        self.name.clear()
        self.kind.clear()

    def _create(self) -> None:
        self.list_created.emit(self.name.text(), self.kind.text())

    def _add(self) -> None:
        self.variant_added.emit(self.entry.text())

    def _remove(self) -> None:
        item = self.list.currentItem()
        if item is not None:
            self.variant_removed.emit(item.text())
