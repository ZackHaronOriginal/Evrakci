"""The box inspector of Şablonlar (final-a .inspector): Settings-style cards about the selected
box: its name, whether it is required, its page and its position in millimetres, then what the
box reads right now with how sure it is, and one primary "Şablonu kaydet" pinned below.

The panel never edits the template: it shows an `InspectorState` and reports edits through
signals. F9 hides and shows it (`setVisible` is remembered, so an empty screen can keep it away
without forgetting what the user chose).
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QEvent, QLocale, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QValidator
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from evrakci.pipeline.templates.model import PAPER_CHECK_NOTE
from evrakci.ui import icons, theme
from evrakci.ui.card_scroll import CardScroll
from evrakci.ui.chrome import ElidedLabel, make_icon
from evrakci.ui.sablon_canvas import MIN_BOX_MM, NUDGE_MM, fmt_mm
from evrakci.ui.sablon_grouping import GroupingDialog
from evrakci.ui.sablon_label_card import LabelCard, LabelState, ShapesDialog
from evrakci.ui.sablon_parts import small_button_style
from evrakci.ui.sablon_read import LEVELS, Shown

KEY_W = 76  # A .kv .r .k
FIELD_W = 64  # A .fld.small
STATE_ROLE = {"ok": "ok", "orta": "text-2", "kontrol": "check-text", "bad": "danger"}


@dataclass
class InspectorState:
    """What the panel shows. mode: "box" (a section), "variable" (no box chosen), "none"."""

    mode: str = "none"
    top: str = ""  # "Kutu 1 / 2"
    title: str = ""
    sub: str = ""
    name: str = ""
    required: bool = False
    page: int = 1
    box: tuple[float, float, float, float] = (0, 0, 0, 0)  # x0, y0, x1, y1 in mm
    sheet: tuple[float, float] = (210.0, 297.0)
    read_title: str = "Okunan"
    shown: Shown | None = None
    busy: bool = False
    hint: str = ""  # shown instead of the cards' geometry when there is no box
    group_key: bool = False  # the variable's "Gruplama anahtarı"
    firm_name: bool = False  # the variable's "Firma adı"
    shapes: tuple[str, ...] = ()  # the variable's "Biçimler"
    compare_chars: int = 0  # grouping compares only this many first characters (0: all)
    label: LabelState | None = None  # box mode: read by its label ("Etikete göre bul")


class MmSpin(QDoubleSpinBox):
    """A millimetre field: Turkish decimal comma, 70,0 / 70,25, no buttons, right aligned."""

    def __init__(self, label: str) -> None:
        super().__init__()
        self.setLocale(QLocale(QLocale.Language.Turkish, QLocale.Country.Turkey))
        self.setDecimals(2)
        self.setSingleStep(NUDGE_MM)
        self.setRange(0.0, 1000.0)
        self.setKeyboardTracking(False)
        self.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.setAccessibleName(label)
        self.setToolTip(label)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(40, super().minimumSizeHint().height())  # four fit in a 312 px card

    def textFromValue(self, value: float) -> str:  # noqa: N802
        return fmt_mm(value)

    def valueFromText(self, text: str) -> float:  # noqa: N802
        try:
            return float(text.strip().replace(",", "."))
        except ValueError:
            return self.value()

    def validate(self, text: str, pos: int):
        clean = text.strip().replace(",", ".")
        if clean in ("", "."):
            return QValidator.State.Intermediate, text, pos
        try:
            float(clean)
        except ValueError:
            return QValidator.State.Invalid, text, pos
        return QValidator.State.Acceptable, text, pos


class RangeSpin(MmSpin):
    """A millimetre field that may be negative (the value range is measured from the label)."""

    def __init__(self, label: str) -> None:
        super().__init__(label)
        self.setRange(-1000.0, 1000.0)


class PageSpin(QSpinBox):
    """The box's page: 1, 2, …, or "son" (-1, the last page); never 0."""

    def __init__(self) -> None:
        super().__init__()
        self.setRange(-1, 999)
        self.setValue(1)
        self.setKeyboardTracking(False)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setAccessibleName("Kutunun sayfası")
        self.setToolTip("Kutunun sayfası (son: son sayfa)")

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(40, super().minimumSizeHint().height())

    def textFromValue(self, value: int) -> str:  # noqa: N802
        return "son" if value == -1 else str(value)

    def valueFromText(self, text: str) -> int:  # noqa: N802
        text = text.strip().lower()
        if text in ("son", "-1", "-"):
            return -1
        try:
            return max(1, int(text))
        except ValueError:
            return self.value()

    def validate(self, text: str, pos: int):
        clean = text.strip().lower()
        if clean in ("", "-", "s", "so", "son") or clean.isdigit():
            ok = clean in ("son", "-1") or clean.isdigit() and int(clean) > 0
            return (QValidator.State.Acceptable if ok else QValidator.State.Intermediate), text, pos
        return QValidator.State.Invalid, text, pos

    def stepBy(self, steps: int) -> None:  # noqa: N802
        value = self.value() + steps
        if value == 0:
            value = 1 if steps > 0 else -1
        self.setValue(value)


class KvRow(QWidget):
    """A .kv .r: a 76 px caption key and a value; 40 px high, no hairlines."""

    def __init__(self, key: str, value: QWidget) -> None:
        super().__init__()
        m = theme.manager()
        self.setMinimumHeight(m.size("row-h"))
        row = QHBoxLayout(self)
        row.setContentsMargins(m.size("s4"), 0, m.size("s4"), 0)
        row.setSpacing(m.size("s3"))
        self.key = QLabel(key)
        self.key.setProperty("kind", "inspector-key")
        self.key.setFixedWidth(KEY_W)
        self.value = value
        row.addWidget(self.key, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(value, 1, Qt.AlignmentFlag.AlignVCenter)


class LevelWidget(QWidget):
    """Güven: icon + word + percent, the app's status line (never colour alone)."""

    def __init__(self) -> None:
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)  # A .st
        self.icon = QLabel()
        self.icon.setFixedSize(16, 16)
        self.word = QLabel()
        self.percent = QLabel()
        self.percent.setProperty("textRole", "secondary")
        for widget in (self.icon, self.word, self.percent):
            row.addWidget(widget)
        row.addStretch(1)
        self._level = "okunmadi"
        theme.follow(self, self._restyle, "level")

    def set(self, level: str, percent: int | None) -> None:
        self._level = level
        icon, state, word = LEVELS[level]
        self.word.setText(word)
        self.word.setProperty("state", state)
        self.word.style().unpolish(self.word)
        self.word.style().polish(self.word)
        self.percent.setText(f"%{percent}" if percent is not None else "")
        self.setAccessibleName(f"Güven: {word}" + (f" %{percent}" if percent is not None else ""))
        self._restyle()

    def _restyle(self) -> None:
        m = theme.manager()
        icon, state, _word = LEVELS[self._level]
        self.icon.setPixmap(icons.pixmap(icon, m.hex(STATE_ROLE[state]), 16))
        self.percent.setFont(m.font("num"))


def _label(text: str, kind: str = "inspector-key") -> QLabel:
    label = QLabel(text)
    if kind == "inspector-key":
        # caption size in the text colour: text-2 on a card measured 6.9:1 (D10 asks 7:1, Q-16)
        label.setProperty("textRole", "caption")
        kind = "inspector-value"
    label.setProperty("kind", kind)
    return label


def _card() -> QFrame:
    card = QFrame()
    card.setProperty("kind", "card")
    return card


class BreakableLabel(QLabel):
    """A word-wrapped label whose shown text carries zero-width break marks; they are display
    only: what is copied from it and what a screen reader gets never contains them."""

    ZWSP = "\u200b"

    def __init__(self) -> None:
        super().__init__()
        QApplication.clipboard().dataChanged.connect(self._clean_clipboard)

    def _clean_clipboard(self) -> None:
        board = QApplication.clipboard()
        text = board.text()
        if self.ZWSP in text and self.hasSelectedText():
            board.setText(text.replace(self.ZWSP, ""))

    def setText(self, text: str) -> None:  # noqa: N802
        super().setText(text)
        self.setAccessibleName(text.replace(self.ZWSP, ""))

    def set_exact(self, text: str) -> None:
        self.setText(_breakable(text))
        self.setToolTip(text if text != "—" else "")


def _breakable(text: str, run: int = 12) -> str:
    """Text with a zero-width space after every character of an unbroken run longer than `run`,
    so a word-wrapped label can break it anywhere. A fixed number of characters per piece would
    make the label's minimum width the width of that many glyphs, which wider fonts (Windows)
    push past a narrow inspector; one character is the least any font needs."""
    out = []
    for word in text.split(" "):
        if len(word) > run:
            word = "\u200b".join(word)
        out.append(word)
    return " ".join(out)


class InspectorPanel(QWidget):
    name_edited = Signal(str)
    required_toggled = Signal(bool)
    group_key_toggled = Signal(bool)
    firm_name_toggled = Signal(bool)
    label_mode_toggled = Signal(bool)
    page_edited = Signal(int)
    box_edited = Signal(tuple)  # x0, y0, x1, y1 in mm
    save_clicked = Signal()
    pattern_edited = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("sablonInspector")
        self.setAccessibleName("Kutu ayrıntısı")
        self._wanted = True  # what F9 chose; the screen may keep the panel away besides
        self._allowed = True
        self._state = InspectorState()
        m = theme.manager()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, m.size("s3"), m.size("s4"), m.size("s3"))
        outer.setSpacing(m.size("s3"))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        scroll.setAccessibleName("Ayrıntılar")
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        col = QVBoxLayout(body)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(m.size("s3"))
        col.addLayout(self._head())
        col.addLayout(self._box_group())
        col.addLayout(self._read_group())
        col.addLayout(self._pattern_group())
        col.addStretch(1)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        self.save = QPushButton(" Şablonu kaydet")
        self.save.setProperty("sizeVariant", "lg")
        self.save.setAccessibleName("Şablonu kaydet")
        self.save.setProperty("action_id", "app.kaydet")
        self.save.setToolTip("Şablonu kaydet (Ctrl+S)")
        self.save.clicked.connect(self.save_clicked)
        outer.addWidget(self.save)
        self.scroll = scroll
        self.card_scroll = CardScroll(scroll, self.save)
        self.name.editingFinished.connect(self._name_done)
        self.required.toggled.connect(self.required_toggled)
        self.group_key.toggled.connect(self.group_key_toggled)
        self.firm_name.toggled.connect(self.firm_name_toggled)
        self.label_mode.toggled.connect(self.label_mode_toggled)
        self.page.valueChanged.connect(self.page_edited)
        for spin in self.spins:
            spin.valueChanged.connect(self._geometry_edited)
        self.setTabOrder(self.shapes_button, self.grouping_button)
        self.setTabOrder(self.grouping_button, self.more)
        self.setTabOrder(self.more, self.name)
        self.setTabOrder(self.name, self.required)
        self.setTabOrder(self.required, self.group_key)
        self.setTabOrder(self.group_key, self.firm_name)
        self.setTabOrder(self.firm_name, self.page)
        previous: QWidget = self.page
        for widget in (*self.spins, self.label_mode, *self.label.tab_chain(),
                       self.pattern):
            self.setTabOrder(previous, widget)
            previous = widget
        self.setTabOrder(previous, self.save)
        theme.follow(self, self._restyle, "sablon-inspector")
        scroll.viewport().installEventFilter(self)
        body.installEventFilter(self)

    # -- fitting ----------------------------------------------------------------------------
    def least_width(self) -> int:
        """What the content needs plus the panel's own frame: the content grows with the font
        (Windows fonts are wider) without the panel being resized, and then it was cut."""
        frame = self.width() - self.scroll.viewport().width() if self.isVisible() else 0
        return self.scroll.widget().minimumSizeHint().width() + max(frame, 0)

    def _fit(self) -> None:
        wanted = self.least_width()
        if wanted != self.minimumWidth():
            self.setMinimumWidth(wanted)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._fit()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        kind = event.type()
        if (watched is self.scroll.viewport() and kind == QEvent.Type.Resize) \
                or (watched is self.scroll.widget() and kind == QEvent.Type.LayoutRequest):
            QTimer.singleShot(0, self, self._fit)
        return super().eventFilter(watched, event)

    # -- building ---------------------------------------------------------------------------
    def _head(self) -> QVBoxLayout:
        m = theme.manager()
        col = QVBoxLayout()
        col.setSpacing(0)
        col.setContentsMargins(m.size("s1"), m.size("s1"), m.size("s1"), 0)
        top = QHBoxLayout()
        self.top = QLabel()
        self.top.setProperty("textRole", "secondary")
        self.more = QToolButton()
        self.more.setProperty("kind", "icon")
        self.more.setProperty("sizeVariant", "sm")
        self.more.setAutoRaise(True)
        self.more.setToolTip("Diğer")
        self.more.setAccessibleName("Kutu için diğer komutlar")
        self.more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        # the template's grouping settings: a dialog, because the cards already fill the panel
        self.grouping = GroupingDialog(self)
        self.grouping_button = QPushButton("Gruplama…")
        self.grouping_button.setProperty("sizeVariant", "sm")
        self.grouping_button.setAccessibleName("Gruplama ayarları")
        self.grouping_button.setToolTip("Şablonun gruplama ayarları: benzerlik payı, güven "
                                        "eşiği, eşdeğer ifadeler ve kaldırılacak ekler")
        self.grouping_button.clicked.connect(self.open_grouping)
        # the value shapes of the variable: a dialog too (the cards fill the panel at 1366 x 768)
        self.shapes = ShapesDialog(self)
        self.shapes_button = QPushButton("Biçimler…")
        self.shapes_button.setProperty("sizeVariant", "sm")
        self.shapes_button.setAccessibleName("Biçimler")
        self.shapes_button.setAutoDefault(False)
        self.shapes_button.clicked.connect(self.open_shapes)
        top.addWidget(self.top, 1)
        top.addWidget(self.shapes_button)
        top.addWidget(self.grouping_button)
        top.addWidget(self.more)
        col.addLayout(top)
        self.title = ElidedLabel("", 8)
        self.title.setProperty("textRole", "page")
        self.sub = QLabel()
        self.sub.setWordWrap(True)  # a long sentence takes a second line (F-sablonlar-03)
        self.sub.setProperty("textRole", "secondary")
        col.addSpacing(m.size("s1"))
        col.addWidget(self.title)
        col.addSpacing(2)
        col.addWidget(self.sub)
        # a template saved before scans were measured at their real paper size (dpi fix)
        self.paper_note = QLabel(PAPER_CHECK_NOTE)
        self.paper_note.setWordWrap(True)
        self.paper_note.setProperty("textRole", "error")
        self.paper_note.setAccessibleName("Şablon uyarısı")
        self.paper_note.setContentsMargins(0, m.size("s2"), 0, 0)  # no gap while it is hidden
        self.paper_note.hide()
        col.addWidget(self.paper_note)
        return col

    def show_paper_note(self, on: bool) -> None:
        self.paper_note.setVisible(on)

    def _box_group(self) -> QVBoxLayout:
        m = theme.manager()
        group = QVBoxLayout()
        group.setSpacing(0)
        self.box_label = _label("Kutu", "group-label")
        group.addWidget(self.box_label)
        self.box_card = _card()
        card = QVBoxLayout(self.box_card)
        card.setContentsMargins(*(m.size("s4"),) * 4)
        card.setSpacing(m.size("s3"))
        name = QVBoxLayout()
        name.setSpacing(m.size("s1"))
        name_label = _label("Ad")
        self.name = QLineEdit()
        self.name.setAccessibleName("Değişken adı")
        name_label.setBuddy(self.name)
        # beside the name, not a row of its own: the cards must fit 1366 x 768 without scrolling
        self.group_key = QCheckBox("Gruplama anahtarı")
        self.group_key.setAccessibleName("Gruplama anahtarı")
        self.group_key.setToolTip("Bir sayfada bu değişkenin değeri değişirse yeni belge başlar.")
        self.firm_name = QCheckBox("Firma adı")
        self.firm_name.setAccessibleName("Firma adı")
        self.firm_name.setToolTip("Bu değişken bir firmayı adıyla bulur; yalnızca adı olan "
                                  "sayfalar adına göre bir firmaya katılır.")
        label_row = QHBoxLayout()
        label_row.addWidget(name_label, 1)
        label_row.addWidget(self.group_key)
        label_row.addWidget(self.firm_name)
        name.addLayout(label_row)
        name.addWidget(self.name)
        card.addLayout(name)
        self.line_row = QWidget()
        line = QHBoxLayout(self.line_row)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(m.size("s2"))
        self.required = QCheckBox("Zorunlu")
        self.required.setAccessibleName("Zorunlu")
        self.page_key = _label("Kutunun sayfası")
        self.page_key.setWordWrap(True)  # the row gives way before the panel does
        self.page = PageSpin()
        self.page.setFixedWidth(FIELD_W)
        self.page_key.setBuddy(self.page)
        line.addWidget(self.required)
        line.addStretch(1)
        line.addWidget(self.page_key)
        line.addWidget(self.page)
        card.addWidget(self.line_row)
        self.geometry = QWidget()
        geometry = QVBoxLayout(self.geometry)
        geometry.setContentsMargins(0, 0, 0, 0)
        geometry.setSpacing(m.size("s1"))
        self.geometry_label = _label("X, Y, genişlik, yükseklik (mm)")
        self.geometry_label.setWordWrap(True)  # wider fonts must not push the panel wider
        grid = QGridLayout()
        grid.setSpacing(m.size("s2"))
        self.spins = [MmSpin(label) for label in ("Kutu X (mm)", "Kutu Y (mm)",
                                                  "Kutu genişliği (mm)", "Kutu yüksekliği (mm)")]
        for column, spin in enumerate(self.spins):
            grid.addWidget(spin, 0, column)
            grid.setColumnStretch(column, 1)
        self.geometry_label.setBuddy(self.spins[0])
        geometry.addWidget(self.geometry_label)
        geometry.addLayout(grid)
        card.addWidget(self.geometry)
        self.label_mode = QCheckBox("Etikete göre bul")
        self.label_mode.setAccessibleName("Etikete göre bul")
        self.label_mode.setToolTip("Değer, sayfanın neresinde olursa olsun etiketinin yanından "
                                   "okunur; çizilen kutu etiketin arama alanı olur.")
        card.addWidget(self.label_mode)
        self.hint = _label("")
        self.hint.setWordWrap(True)
        card.addWidget(self.hint)
        group.addWidget(self.box_card)
        self.label = LabelCard(RangeSpin)
        group.addWidget(self.label)
        return group

    def _read_group(self) -> QVBoxLayout:
        m = theme.manager()
        group = QVBoxLayout()
        group.setSpacing(0)
        self.read_label = _label("Okunan", "group-label")
        group.addWidget(self.read_label)
        self.read_card = _card()
        card = QVBoxLayout(self.read_card)
        card.setContentsMargins(0, m.size("s1"), 0, m.size("s1"))
        card.setSpacing(0)
        self.read_value = BreakableLabel()
        self.read_value.setProperty("kind", "inspector-value")
        self.read_value.setWordWrap(True)
        self.read_value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.read_value.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.level = LevelWidget()
        self.read_note = QLabel()
        self.read_note.setProperty("kind", "inspector-key")
        self.read_note.setWordWrap(True)
        self.value_row = KvRow("Değer", self.read_value)
        self.level_row = KvRow("Güven", self.level)
        self.note_row = KvRow("Not", self.read_note)
        for row in (self.value_row, self.level_row, self.note_row):
            card.addWidget(row)
        group.addWidget(self.read_card)
        return group

    def open_shapes(self) -> None:
        self.shapes.set_error("")
        self.shapes.exec()
        self.shapes_button.setFocus(Qt.FocusReason.OtherFocusReason)

    def _pattern_group(self) -> QVBoxLayout:
        """The template's file-name pattern: A shows it in Dışa Aktar per job, the template's own
        default still has to be set somewhere (a card under the read, in the free space)."""
        m = theme.manager()
        group = QVBoxLayout()
        group.setSpacing(0)
        self.pattern_label = _label("Dosya adı", "group-label")
        group.addWidget(self.pattern_label)
        self.pattern_card = _card()
        card = QVBoxLayout(self.pattern_card)
        card.setContentsMargins(*(m.size("s4"),) * 4)
        card.setSpacing(m.size("s1"))
        row = QHBoxLayout()
        row.setSpacing(m.size("s2"))
        self.pattern = QLineEdit()
        self.pattern.setPlaceholderText("Örn. {Ticaret Sicil No} - {Yeni Ünvan}")
        self.pattern.setAccessibleName("Dosya adı kalıbı")
        self.pattern.setToolTip("Dışa aktarılan her belgenin adı. Değişkenleri {Ad} ile yazın, "
                                "örn. {Ticaret Sicil No} - {Yeni Ünvan}.")
        self.pattern_label.setBuddy(self.pattern)
        suffix = QLabel(".pdf")
        suffix.setProperty("textRole", "secondary")
        row.addWidget(self.pattern, 1)
        row.addWidget(suffix)
        card.addLayout(row)
        self.pattern_error = QLabel()
        self.pattern_error.setWordWrap(True)
        self.pattern_error.setProperty("state", "bad")
        self.pattern_error.setAccessibleName("Dosya adı kalıbı hatası")
        self.pattern_error.hide()
        card.addWidget(self.pattern_error)
        group.addWidget(self.pattern_card)
        self.pattern.editingFinished.connect(self.pattern_edited)
        self.pattern.textEdited.connect(lambda _t: self.set_pattern_error(""))
        return group

    def open_grouping(self) -> None:
        self.grouping.set_error("")
        self.grouping.exec()
        self.grouping_button.setFocus(Qt.FocusReason.OtherFocusReason)

    def set_pattern_error(self, text: str) -> None:
        """The message at the field (what is wrong and how to mend it); gone at the next key."""
        self.pattern_error.setText(text)
        self.pattern_error.setVisible(bool(text))
        self.pattern.setProperty("invalid", bool(text))

    def _restyle(self) -> None:
        m = theme.manager()
        self.title.setFont(m.font("page"))
        self.read_value.setFont(m.font("value"))
        self.more.setIcon(make_icon("ellipsis", "icon", m.size("icon-sm")))
        self.more.setStyleSheet("QToolButton::menu-indicator { image: none; width: 0; } "
                                + small_button_style(m.title_band().control_height))
        self.save.setIcon(make_icon("save", "text-on-accent", m.size("icon-sm")))
        self.save.setMinimumHeight(m.size("lg-h"))
        pad = m.size("s2")
        for spin in (*self.spins, self.page):
            spin.setFont(m.font("num"))
            # A's field has no spin buttons: their sub-controls get no room, the text its own
            # margins (Qt's NoButtons leaves the line edit one pixel wide under the stylesheet)
            kind = type(spin).__mro__[1].__name__
            spin.setStyleSheet(f"{kind}::up-button, {kind}::down-button "
                               "{ width: 0; border: 0; } "
                               f"{kind}::up-arrow, {kind}::down-arrow "
                               "{ image: none; width: 0; height: 0; }")
            spin.lineEdit().setTextMargins(pad, 0, pad, 0)

    # -- visibility (F9) --------------------------------------------------------------------
    def setVisible(self, visible: bool) -> None:  # noqa: N802
        self._wanted = visible
        super().setVisible(visible and self._allowed)

    def isHidden(self) -> bool:  # noqa: N802
        return not self._wanted

    def allow(self, allowed: bool) -> None:
        """Keep the panel away (no template) without losing what F9 chose."""
        self._allowed = allowed
        super().setVisible(self._wanted and allowed)

    # -- showing a state --------------------------------------------------------------------
    def show_state(self, state: InspectorState) -> None:
        # A refresh (a read finishing, a canvas signal) that leaves the variable's name as it was
        # must not overwrite what the user is typing in the focused field.
        keep_typing = self.name.hasFocus() and state.name == self._state.name
        self._state = state
        box_mode, has = state.mode == "box", state.mode != "none"
        self.top.setText(state.top)
        self.title.setText(state.title)
        self.sub.setText(state.sub)
        self.sub.setVisible(bool(state.sub))
        fields = (self.name, self.required, self.group_key, self.firm_name, self.label_mode,
                  self.page, *self.spins)
        for widget in fields:
            widget.blockSignals(True)
        if not keep_typing:
            self.name.setText(state.name)
        self.required.setChecked(state.required)
        self.group_key.setChecked(state.group_key)
        self.group_key.setVisible(has)
        self.firm_name.setChecked(state.firm_name)
        self.firm_name.setVisible(has)
        self.label_mode.setChecked(state.label is not None)
        self.page.setValue(state.page)
        self._set_geometry(state)
        for widget in fields:
            widget.blockSignals(False)
        for widget in (self.page_key, self.page, self.geometry, self.label_mode):
            widget.setVisible(box_mode)
        self.geometry_label.setText(
            ("Arama alanı: " if state.label is not None else "") + "X, Y, genişlik, yükseklik (mm)")
        self.label.setVisible(box_mode and state.label is not None)
        if state.label is not None:
            self.label.show_state(state.label)
        self.shapes_button.setVisible(has)
        count = len(state.shapes)
        self.shapes_button.setText(f"Biçimler ({count})…" if count else "Biçimler…")
        self.shapes_button.setToolTip("Değerin uyması gereken biçimler: " + ", ".join(state.shapes)
                                      if count else "Değerin uyması gereken biçimler")
        self.shapes.show_shapes(state.name, list(state.shapes), state.compare_chars)
        self.hint.setText(state.hint)
        self.hint.setVisible(bool(state.hint))
        for widget in (self.box_label, self.box_card, self.read_label, self.read_card):
            widget.setVisible(has)
        self.read_label.setText(state.read_title)
        self._show_read(state)
        self.more.setEnabled(has)

    def _show_read(self, state: InspectorState) -> None:
        shown = state.shown
        if state.busy:
            self.read_value.setText("Okunuyor…")
            self.level.set("okunmadi", None)
            self.note_row.setVisible(False)
            return
        if shown is None:
            self.read_value.setText("—")
            self.level.set("okunmadi", None)
            self.note_row.setVisible(False)
            return
        # a long unbroken run (bar code, garbage) may break anywhere (zero-width spaces) so it
        # wraps in the column instead of widening the inspector; the tooltip holds the exact
        # text (F-sablonlar-01)
        text = shown.text or "—"
        self.read_value.set_exact(text)
        self.level.set(shown.level, shown.percent)
        self.read_note.setText(shown.note)
        self.note_row.setVisible(bool(shown.note))
        self.value_row.setAccessibleName(f"Değer: {shown.text or 'okunmadı'}")

    def _set_geometry(self, state: InspectorState) -> None:
        x0, y0, x1, y1 = state.box
        sheet_w, sheet_h = state.sheet
        x, y, w, h = self.spins
        x.setRange(0.0, max(0.0, sheet_w - MIN_BOX_MM))
        y.setRange(0.0, max(0.0, sheet_h - MIN_BOX_MM))
        w.setRange(MIN_BOX_MM, sheet_w)
        h.setRange(MIN_BOX_MM, sheet_h)
        for spin, value in zip(self.spins, (x0, y0, x1 - x0, y1 - y0), strict=True):
            spin.setValue(round(value, 2))

    def set_box(self, box: tuple[float, float, float, float]) -> None:
        """The box moved on the canvas: refresh the four fields without reporting an edit."""
        self._state.box = box
        for spin in self.spins:
            spin.blockSignals(True)
        self._set_geometry(self._state)
        for spin in self.spins:
            spin.blockSignals(False)

    # -- edits ------------------------------------------------------------------------------
    def _name_done(self) -> None:
        text = self.name.text().strip()
        if text != self._state.name:
            self.name_edited.emit(text)

    def _geometry_edited(self, _value: float) -> None:
        x, y, w, h = (spin.value() for spin in self.spins)
        self.box_edited.emit((round(x, 2), round(y, 2), round(x + w, 2), round(y + h, 2)))
