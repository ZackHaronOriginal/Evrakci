"""The Değerler inspector (A's "Kaynak" side): the page crop around the selected value, what
was read and the suggestion, and the three actions.

The crop is painted (no widget per box); pages render in a worker thread and are kept in a
small cache, so moving through 1,000 documents never blocks typing.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import QObject, QPointF, QRectF, QRunnable, QSize, Qt, QThreadPool, Signal
from PySide6.QtGui import QFont, QFontMetrics, QImage, QMouseEvent, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractButton,
    QBoxLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from evrakci.ui import gc_guard, theme
from evrakci.ui.card_scroll import CardScroll
from evrakci.ui.chrome import ElidedLabel, make_icon, press_on_enter
from evrakci.ui.degerler_table import paint_level, paint_marked

SIDE_W = 368  # A: Değerler inspector
WELL_H = 168  # A: .well height at 100 % text (240 at 150 %)
MARGIN = 16  # the crop keeps at least this much paper around the value's box
CACHE = 12


def well_height() -> int:
    return min(240, round(WELL_H * theme.manager().text_scale() / 100))


# Page images, rendered off the window thread
class _Relay(QObject):
    done = Signal(str, int, QImage)


class _Render(QRunnable):
    def __init__(self, relay: _Relay, render: Callable[[str, int], QImage], pid: str,
                 dpi: int) -> None:
        super().__init__()
        self.relay, self.render, self.pid, self.dpi = relay, render, pid, dpi

    def run(self) -> None:
        with gc_guard.working():
            try:
                image = self.render(self.pid, self.dpi)
            except Exception:  # noqa: BLE001 - a missing or broken batch file shows no crop
                image = QImage()
            self.relay.done.emit(self.pid, self.dpi, image)


class PageImages(QObject):
    """`get(pid, dpi)` returns a cached image or None and renders it in the background;
    `ready` fires when it arrives."""

    ready = Signal(str, int)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.render: Callable[[str, int], QImage] | None = None
        self._cache: OrderedDict[tuple[str, int], QImage] = OrderedDict()
        self._pending: set[tuple[str, int]] = set()
        self._relay = _Relay()
        self._relay.done.connect(self._done)

    def clear(self) -> None:
        self._cache.clear()

    def get(self, pid: str, dpi: int) -> QImage | None:
        key = (pid, dpi)
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        if self.render is not None and key not in self._pending:
            self._pending.add(key)
            gc_guard.install()  # cyclic garbage is never collected on the worker
            QThreadPool.globalInstance().start(_Render(self._relay, self.render, pid, dpi))
        return None

    def _done(self, pid: str, dpi: int, image: QImage) -> None:
        self._pending.discard((pid, dpi))
        self._cache[(pid, dpi)] = image
        while len(self._cache) > CACHE:
            self._cache.popitem(last=False)
        self.ready.emit(pid, dpi)


@dataclass(frozen=True)
class Crop:
    """What the source view shows: a page and the boxes on it (mm)."""

    pid: str
    box: tuple[float, float, float, float] | None
    others: tuple[tuple[str, str, tuple[float, float, float, float]], ...] = ()  # key, name, box


class SourceView(QWidget):
    """A's well with the scanned paper: the selected value's box outlined in paper-box.
    Clicking another variable's box asks for that value (`box_clicked(key)`)."""

    box_clicked = Signal(str)

    def __init__(self, images: PageImages, parent=None) -> None:
        super().__init__(parent)
        self.images = images
        self.crop: Crop | None = None
        self.zoom = 200
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.trim = 0  # px given back to a header line that wraps (the card keeps its height)
        self.fit()
        images.ready.connect(lambda *_: self.update())
        theme.follow(self, self.fit, "degerler-well")

    def fit(self) -> None:
        self.setFixedHeight(max(well_height() // 2, well_height() - self.trim))

    def set_crop(self, crop: Crop | None, description: str = "") -> None:
        self.crop = crop
        self.setAccessibleName(description or "Kaynak kesiti")
        self.update()

    def set_zoom(self, percent: int) -> None:
        self.zoom = percent
        self.update()

    def px_per_mm(self) -> float:
        """The scale the crop is drawn at: the zoom's, but never so large that the value's
        box (plus MARGIN on each side) would be cut, the evidence the user checks."""
        scale = 96 / 25.4 * self.zoom / 100
        box = self.crop.box if self.crop is not None else None
        if box is None:
            return scale
        paper = self.paper_rect()
        room_w = max(1.0, paper.width() - 2 * MARGIN)
        room_h = max(1.0, paper.height() - 2 * MARGIN)
        width, height = max(0.5, box[2] - box[0]), max(0.5, box[3] - box[1])
        return min(scale, room_w / width, room_h / height)

    def _dpi(self) -> int:
        wanted = self.px_per_mm() * 25.4 * self.devicePixelRatioF()
        return int(min(400, max(48, -(-wanted // 48) * 48)))

    def paper_rect(self) -> QRectF:
        """The paper inside the well, s2 in from every edge (A's crop: a sheet with margin
        on all sides, so the box is never cut by the well)."""
        m = theme.manager()
        s = m.size("s2")
        return QRectF(self.rect()).adjusted(s, s, -s, -s)

    def _origin(self, image: QImage | None, dpi: int) -> QPointF:
        """Top-left of the visible page area in mm: the value's box in the middle of the
        crop, moved only as far as the page's edges allow (never so far the box is cut)."""
        if self.crop is None or self.crop.box is None:
            return QPointF(0, 0)
        scale = self.px_per_mm()
        paper = self.paper_rect()
        view_w, view_h = paper.width() / scale, paper.height() / scale
        x0, y0, x1, y1 = self.crop.box
        x = (x0 + x1) / 2 - view_w / 2
        y = (y0 + y1) / 2 - view_h / 2
        if image is not None and not image.isNull():
            width_mm, height_mm = image.width() / dpi * 25.4, image.height() / dpi * 25.4
            x = min(x, width_mm - view_w)
            y = min(y, height_mm - view_h)
        x, y = max(0.0, x), max(0.0, y)
        margin = MARGIN / scale  # the page edge may push it, but the box stays whole
        x = min(max(x, x1 + margin - view_w), x0 - margin) if x1 - x0 + 2 * margin <= view_w \
            else x
        y = min(max(y, y1 + margin - view_h), y0 - margin) if y1 - y0 + 2 * margin <= view_h \
            else y
        return QPointF(max(0.0, x), max(0.0, y))

    def _to_view(self, box: tuple[float, float, float, float], origin: QPointF) -> QRectF:
        scale = self.px_per_mm()
        paper = self.paper_rect()
        return QRectF(paper.left() + (box[0] - origin.x()) * scale,
                      paper.top() + (box[1] - origin.y()) * scale,
                      (box[2] - box[0]) * scale, (box[3] - box[1]) * scale)

    def paintEvent(self, _event) -> None:  # noqa: N802
        m = theme.manager()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        well = QPainterPath()
        well.addRoundedRect(QRectF(self.rect()), m.size("r-control"), m.size("r-control"))
        painter.setClipPath(well)
        painter.fillRect(self.rect(), m.color("well"))
        if self.crop is None:
            return
        paper = self.paper_rect()
        dpi = self._dpi()
        image = self.images.get(self.crop.pid, dpi)
        origin = self._origin(image, dpi)
        sheet = QPainterPath()
        sheet.addRoundedRect(paper, m.size("r-paper"), m.size("r-paper"))
        painter.fillPath(sheet, m.color("paper"))
        if image is not None and not image.isNull():
            px = dpi / 25.4
            scale = self.px_per_mm()
            source = QRectF(origin.x() * px, origin.y() * px,
                            paper.width() / scale * px, paper.height() / scale * px)
            painter.save()
            painter.setClipPath(sheet, Qt.ClipOperation.IntersectClip)
            painter.drawImage(paper, image, source)
            painter.restore()
        if self.crop.box is not None:
            target = self._to_view(self.crop.box, origin).adjusted(-4, -2, 4, 2)
            painter.setPen(QPen(m.color("paper-box"), 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(target, 2, 2)

    def _hit(self, pos: QPointF) -> tuple[str, str] | None:
        if self.crop is None:
            return None
        image = self.images.get(self.crop.pid, self._dpi())
        origin = self._origin(image, self._dpi())
        for key, name, box in self.crop.others:
            if self._to_view(box, origin).adjusted(-4, -2, 4, 2).contains(pos):
                return key, name
        return None

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        hit = self._hit(event.position())
        self.setCursor(Qt.CursorShape.PointingHandCursor if hit else Qt.CursorShape.ArrowCursor)
        self.setToolTip(f"{hit[1]} değerine git" if hit else "")

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        hit = self._hit(event.position())
        if hit is not None and event.button() == Qt.MouseButton.LeftButton:
            self.box_clicked.emit(hit[0])


class MarkedText(QWidget):
    """OCR text with tinted characters (see degerler_table.paint_marked). Text without marks
    that does not fit wraps at word breaks (A: a long firm name at 150 %)."""

    def __init__(self, role: str, style: str = "uncertain", parent=None) -> None:
        super().__init__(parent)
        self.role = role  # "read" (panel size), "big" (page size, semibold) or "body" (one line)
        self.style = style
        self.text = ""
        self.marks: tuple[int, ...] = ()
        self.colour = "text"
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        if role == "body":
            self.setMinimumWidth(0)
        theme.follow(self, self._resize, "marked")

    def font_(self) -> QFont:
        m = theme.manager()
        font = m.font("value")
        size, weight = {"read": ("fs-panel", QFont.Weight.Normal),
                        "body": ("fs-body", QFont.Weight.Normal),
                        "big": ("fs-page", QFont.Weight.DemiBold)}[self.role]
        font.setPixelSize(m.size(size))
        font.setWeight(weight)
        font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 101)
        return font

    def _line(self) -> int:
        return theme.manager().size({"read": "lh-panel", "body": "lh-body"}.get(self.role,
                                                                                    "lh-page"))

    def _wraps(self, width: int) -> bool:
        metrics = QFontMetrics(self.font_())
        return (self.role != "body" and not self.marks and width > 0
                and metrics.horizontalAdvance(self.text) > width)

    def _resize(self) -> None:
        height = self._line()
        if self._wraps(self.width()):
            flags = int(Qt.TextFlag.TextWordWrap)
            box = QFontMetrics(self.font_()).boundingRect(0, 0, self.width(), 10_000, flags,
                                                          self.text)
            lines = max(1, -(-box.height() // QFontMetrics(self.font_()).lineSpacing()))
            height = lines * self._line()
        self.setFixedHeight(height)
        self.update()

    def set(self, text: str, marks: tuple[int, ...] = (), colour: str = "text") -> None:
        self.text, self.marks, self.colour = text, marks, colour
        self.setAccessibleName(text)
        self.setToolTip(text)
        self._resize()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self.height() != self._line() or self._wraps(self.width()):
            self._resize()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(120, self.height())

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        colour = theme.manager().color(self.colour)
        if self._wraps(self.width()):
            painter.setFont(self.font_())
            painter.setPen(colour)
            painter.drawText(self.rect(), int(Qt.TextFlag.TextWordWrap)
                             | int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop),
                             self.text)
            return
        paint_marked(painter, QRectF(self.rect()), self.text, self.font_(), colour, self.marks,
                     self.style)


class _CaptionFonts:
    def __init__(self) -> None:
        m = theme.manager()
        self.body = m.font("caption")
        self.strong = m.font("caption-strong")
        self.num = m.font("caption-num")


class LevelText(QWidget):
    """Güven in the meta row: icon + word + percent, then a quiet note ("2 karakter belirsiz")."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.level = "emin"
        self.percent: int | None = None
        self.note = ""
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        theme.follow(self, lambda: self.setFixedHeight(theme.manager().size("lh-caption") + 2),
                     f"degerler-level-{id(self)}")

    def set(self, level: str, percent: int | None, note: str = "") -> None:
        from evrakci.ui.degerler_model import LEVELS

        self.level, self.percent, self.note = level, percent, note
        word = LEVELS[level][2]
        self.setAccessibleName(" ".join(p for p in (
            f"Güven: {word}", f"%{percent}" if percent is not None else "", note) if p))
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        from evrakci.ui.degerler_table import level_width

        m = theme.manager()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        fonts = _CaptionFonts()
        rect = QRectF(self.rect())
        paint_level(painter, rect, self.level, self.percent, fonts,
                    theme.manager().inline_icon())
        if self.note:
            left = level_width(self.level, self.percent, fonts) - 2 + m.size("s4")
            painter.setFont(fonts.body)
            painter.setPen(m.color("text-2"))
            painter.drawText(rect.adjusted(left, 0, 0, 0),
                             Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.note)


def _caption(text: str = "", wrap: bool = False) -> QLabel:
    label = QLabel(text)
    label.setProperty("textRole", "caption")
    label.setProperty("kind", "inspector-value")  # text colour: text-2 was 6.0-6.4:1 (Q-16)
    label.setWordWrap(wrap)
    return label


def _icon_button(icon: str, name: str, slot: Callable[[], None]) -> QToolButton:
    button = QToolButton()
    button.setProperty("kind", "icon")
    button.setProperty("sizeVariant", "sm")
    button.setAutoRaise(True)
    button.setIcon(make_icon(icon))
    button.setToolTip(name)
    button.setAccessibleName(name)
    button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
    button.clicked.connect(slot)
    theme.follow(button, lambda: button.setIcon(make_icon(icon)), f"degerler-ib-{icon}")
    return button


class SourceCard(QFrame):
    """"Sicil no / Belge 16, sayfa 72" with zoom out / in / whole page, and the crop well."""

    def __init__(self, images: PageImages, parent=None) -> None:
        super().__init__(parent)
        m = theme.manager()
        self.setProperty("kind", "card")
        self.setAccessibleName("Kaynak")
        col = QVBoxLayout(self)
        col.setContentsMargins(m.size("s3"), m.size("s3"), m.size("s3"), m.size("s4"))
        col.setSpacing(0)
        head = QHBoxLayout()
        head.setContentsMargins(m.size("s1"), 0, 0, m.size("s3"))
        head.setSpacing(m.size("s1"))
        words = QVBoxLayout()
        words.setSpacing(0)
        self.title = ElidedLabel("")  # a long variable name elides; tooltip = full name (F-02)
        self.title.setFont(m.font("body-strong"))
        self.meta = _caption(wrap=True)
        words.addWidget(self.title)
        words.addWidget(self.meta)
        head.addLayout(words, 1)
        self.zoom_out = _icon_button("zoom-out", "Uzaklaştır (Ctrl+-)", lambda: None)
        self.zoom_out.setProperty("action_id", "app.uzaklastir")
        self.zoom_in = _icon_button("zoom-in", "Yakınlaştır (Ctrl++)", lambda: None)
        self.zoom_in.setProperty("action_id", "app.yakinlastir")
        self.whole = _icon_button("maximize-2", "Sayfanın tamamı (Boşluk)", lambda: None)
        self.whole.setProperty("action_id", "degerler.tum_sayfa")
        for button in (self.zoom_out, self.zoom_in, self.whole):
            head.addWidget(button, 0, Qt.AlignmentFlag.AlignTop)
        col.addLayout(head)
        self.view = SourceView(images)
        col.addWidget(self.view)
        # Nothing selected: A's blank well with the scan-text mark and one sentence
        self.blank = QFrame()
        self.blank.setProperty("kind", "well")
        self.blank.setFixedHeight(well_height())
        blank = QVBoxLayout(self.blank)
        blank.setContentsMargins(m.size("s6"), 0, m.size("s6"), 0)
        blank.setSpacing(m.size("s2"))
        blank.addStretch(1)
        self.blank_icon = QLabel()
        self.blank_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.blank_text = QLabel("Tablodan bir değer seçince sayfadaki yeri, okunan değer ve "
                                 "öneri burada görünür.")
        self.blank_text.setWordWrap(True)
        self.blank_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.blank_text.setProperty("textRole", "secondary")
        blank.addWidget(self.blank_icon)
        blank.addWidget(self.blank_text)
        blank.addStretch(1)
        col.addWidget(self.blank)
        theme.follow(self, self._restyle, "degerler-source")

    def _restyle(self) -> None:
        m = theme.manager()
        self.blank_icon.setPixmap(make_icon("scan-text", size=m.size("icon-md")).pixmap(
            m.size("icon-md"), m.size("icon-md")))
        self.blank.setFixedHeight(well_height())
        self.title.setFont(m.font("body-strong"))

    def show_blank(self, title: str, meta: str) -> None:
        self.title.setText(title)
        self.meta.setText(meta)
        for widget in (self.zoom_out, self.zoom_in, self.whole, self.view):
            widget.hide()
        self.blank.show()

    def fit_well(self) -> None:
        """The meta line may wrap (e.g. "· zorunlu" at 150 % text): the well gives back that
        height, so the card keeps the height the whole-card rule was checked with."""
        width = self.meta.width()
        text = self.meta.text()
        trim = 0
        if width > 40 and text:
            metrics = self.meta.fontMetrics()
            box = metrics.boundingRect(0, 0, width, 10_000, Qt.TextFlag.TextWordWrap, text)
            trim = max(0, round(box.height() / metrics.lineSpacing()) - 1) * metrics.lineSpacing()
        if trim != self.view.trim:
            self.view.trim = trim
            self.view.fit()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.fit_well()

    def show_crop(self, title: str, meta: str, crop: Crop | None, description: str) -> None:
        self.title.setText(title)
        self.meta.setText(meta)
        self.fit_well()
        self.blank.hide()
        for widget in (self.zoom_out, self.zoom_in, self.whole, self.view):
            widget.show()
        self.view.set_crop(crop, description)


MAX_READINGS = 4  # I-19: rows in "Tüm okumalar"; the rest is "+N daha"


@dataclass(frozen=True)
class ReadingItem:
    """One row of "Tüm okumalar": a section's reading, as the card shows it."""

    name: str
    text: str
    marks: tuple[int, ...]
    percent: int
    suggested: bool
    problem: str = ""


class _ReadingHit(QAbstractButton):
    """The invisible button over a reading row: the mouse path of Alt+1..Alt+4 (Okuma seç)."""

    def paintEvent(self, event) -> None:  # noqa: N802
        pass


class ReadingRow(QFrame):
    """A clickable reading (at least 32 px high, AUD-HIT-03; it grows with its content):
    section, text in the body style (one line, elided), Güven %, and the words "Öneri" (with
    an icon) / the problem under it. Click = put it into the editor; a reading without text
    shows "boş" and cannot be picked."""

    picked = Signal()
    MIN_HEIGHT = 32

    def __init__(self, item: ReadingItem, parent=None) -> None:
        super().__init__(parent)
        m = theme.manager()
        self.item = item
        self.pickable = bool(item.text)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # the keys are F2 + Alt+digit
        if self.pickable:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(self.MIN_HEIGHT)
        self.setToolTip(item.text)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)  # the rows are at least 32 px high anyway
        outer.setSpacing(0)
        row = QHBoxLayout()
        row.setSpacing(m.size("s2"))
        self.name = _caption(item.name)
        self.text = MarkedText("body")
        self.text.set(item.text or "boş", item.marks if item.text else (),
                      "text" if item.text else "text-2")
        self.text.setToolTip(item.text)
        self.percent = _caption(f"%{item.percent}")
        row.addWidget(self.name)
        row.addWidget(self.text, 1)
        row.addWidget(self.percent)
        outer.addLayout(row)
        # the second line (only when there is something to say): the "Öneri" tag, the problem
        notes = QHBoxLayout()
        notes.setSpacing(m.size("s2"))
        self.icon = QLabel()
        self.tag = _caption("Öneri" if item.suggested else "")
        self.problem = _caption(item.problem, wrap=True)
        notes.addWidget(self.icon)
        notes.addWidget(self.tag)
        notes.addWidget(self.problem)
        notes.addStretch(1)
        outer.addLayout(notes)  # parents the labels: only then may they be shown or hidden
        self.icon.setVisible(item.suggested)
        self.tag.setVisible(item.suggested)
        self.problem.setVisible(bool(item.problem))
        for label in (self.name, self.text, self.percent, self.icon, self.tag, self.problem):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAccessibleName(" ".join(p for p in (
            f"{item.name}: {item.text or 'boş'}", f"%{item.percent}",
            "Öneri" if item.suggested else "", item.problem) if p))
        self.hit = _ReadingHit(self)  # a real button: the tab's mouse path for "Okuma seç"
        self.hit.setProperty("action_id", "degerler.okuma_sec")
        self.hit.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.hit.setEnabled(self.pickable)
        self.hit.setAccessibleName(self.accessibleName())
        if self.pickable:
            self.hit.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hit.clicked.connect(self.picked)
        self.hit.raise_()
        theme.follow(self, self._restyle, f"degerler-reading-{id(self)}")

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.hit.setGeometry(self.rect())

    def _restyle(self) -> None:
        m = theme.manager()
        size = m.size("icon-sm")
        self.icon.setPixmap(make_icon("check", "icon", size).pixmap(size, size))
        self.name.setFixedWidth(QFontMetrics(self.name.font()).horizontalAdvance("Bölüm 99"))
        # AUD-HIT-03: at least 32 px and at least the control height, which grows with the text
        self.setMinimumHeight(max(self.MIN_HEIGHT, m.size("control-h")))

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.pickable:
            self.picked.emit()
            event.accept()
            return
        super().mousePressEvent(event)


class ValueCard(QFrame):
    """Okunan (with uncertain characters), Öneri (with the changes marked), Güven and why."""

    reading_picked = Signal(int)  # the row's index in "Tüm okumalar"

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        m = theme.manager()
        self.setProperty("kind", "card")
        self.setAccessibleName("Okunan değer")
        col = QVBoxLayout(self)
        col.setContentsMargins(m.size("s4"), m.size("s4"), m.size("s4"), m.size("s4"))
        col.setSpacing(0)
        self.read_label = _caption("Okunan")
        self.read = MarkedText("read")
        self.suggestion_label = _caption("Öneri")
        self.suggestion = MarkedText("big", "changed")
        self.level = LevelText()
        self.why = _caption("", wrap=True)
        self.vote = _caption("", wrap=True)  # "Oylama: 3/4 sayfa" of a voted document
        self.vote.hide()
        col.addWidget(self.read_label)
        col.addSpacing(2)
        col.addWidget(self.read)
        self.read_gap = m.size("s3")
        col.addSpacing(self.read_gap)
        col.addWidget(self.suggestion_label)
        col.addSpacing(2)
        col.addWidget(self.suggestion)
        self.readings_box = QFrame()
        self.readings_col = QVBoxLayout(self.readings_box)
        self.readings_col.setContentsMargins(0, m.size("s1"), 0, 0)
        self.readings_col.setSpacing(m.size("s1"))
        self.readings_label = _caption("Tüm okumalar")
        self.readings_col.addWidget(self.readings_label)
        self.reading_rows: list[ReadingRow] = []
        self.more = _caption("")
        self.readings_col.addWidget(self.more)
        self.readings_box.hide()
        self.has_readings = False
        self._in_card = col
        col.addWidget(self.readings_box)
        col.addSpacing(m.size("s1"))
        col.addWidget(self.level)
        col.addSpacing(m.size("s1"))
        col.addWidget(self.vote)
        col.addWidget(self.why)
        self._spacer = col.itemAt(3).spacerItem()

    def set_vote(self, lines: list[str]) -> None:
        """The vote line(s) of a document made by content grouping; empty hides them."""
        self.vote.setText("\n".join(lines))
        self.vote.setVisible(bool(lines))
        self.layout().invalidate()

    def show_flagged(self, read: str, uncertain: tuple[int, ...], suggestion: str,
                     changes: tuple[int, ...]) -> None:
        self.read_label.show()
        self.read.show()
        self.read.set(read or "boş", uncertain if read else (), "text" if read else "text-2")
        self._spacer.changeSize(0, self.read_gap)
        self.suggestion_label.setVisible(bool(suggestion))
        self.suggestion.setVisible(bool(suggestion))
        self.suggestion.set(suggestion, changes)
        self.layout().invalidate()

    def set_readings(self, items: list[ReadingItem]) -> None:
        """"Tüm okumalar": only with two or more readings; at most MAX_READINGS rows, then
        "+N daha"."""
        for row in self.reading_rows:
            self.readings_col.removeWidget(row)
            row.hide()
            row.deleteLater()
        self.reading_rows = []
        shown = items[:MAX_READINGS] if len(items) >= 2 else []
        for number, item in enumerate(shown):
            row = ReadingRow(item)
            row.picked.connect(lambda n=number: self.reading_picked.emit(n))
            self.readings_col.insertWidget(1 + number, row)
            self.reading_rows.append(row)
        extra = len(items) - len(shown) if shown else 0
        self.more.setText(f"+{extra} daha")
        self.more.setVisible(extra > 0)
        self.has_readings = bool(shown)
        self.sync_readings()
        self.layout().invalidate()

    def sync_readings(self) -> None:
        """The block shows with readings, and only while this card shows (it can sit outside)."""
        self.readings_box.setVisible(self.has_readings and not self.isHidden())

    def split_readings(self, stack: QVBoxLayout | None) -> None:
        """Bigger text: the whole card (with its rows) is taller than a short window's panel,
        and a card taller than the panel cannot scroll whole. "Tüm okumalar" then is a card of
        its own under this one (`stack` = the panel's column); at normal text it stays inside
        (stack is None)."""
        box, margin = self.readings_box, theme.manager().size("s4")
        split = stack is not None
        if split == (box.property("kind") == "card"):
            return
        if split:
            self._in_card.removeWidget(box)
            box.setProperty("kind", "card")
            stack.insertWidget(stack.indexOf(self) + 1, box)
            self.readings_col.setContentsMargins(margin, margin, margin, margin)
        else:
            stack_layout = box.parentWidget().layout()
            stack_layout.removeWidget(box)
            box.setProperty("kind", "")
            self.readings_col.setContentsMargins(0, theme.manager().size("s1"), 0, 0)
            self._in_card.insertWidget(self._in_card.indexOf(self.level) - 1, box)
        box.setParent(self if not split else stack.parentWidget())
        box.style().unpolish(box)
        box.style().polish(box)
        self.sync_readings()
        self.layout().invalidate()

    def show_value(self, text: str, colour: str = "text") -> None:
        """A value without a suggestion (A's Örnek card): "Okunan" + the value large."""
        self.read_label.show()
        self.read.hide()
        self._spacer.changeSize(0, 0)
        self.suggestion_label.hide()
        self.suggestion.show()
        self.suggestion.set(text, (), colour)
        self.layout().invalidate()


class _Scroll(QScrollArea):
    """Takes its content's height, so the actions follow the cards; scrolls when short."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # the cards inside take the focus (Q-16)

    def sizeHint(self) -> QSize:  # noqa: N802
        widget = self.widget()
        if widget is None:
            return super().sizeHint()
        layout = widget.layout()
        width = self.viewport().width() or widget.width()
        height = (layout.totalHeightForWidth(width) if layout.hasHeightForWidth()
                  else widget.sizeHint().height())
        return QSize(widget.sizeHint().width(), height)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(0, 0)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if event.oldSize().width() != event.size().width():
            self.updateGeometry()  # wrapped text: a new width is a new height


class _OnceButton(QPushButton):
    """A double click is one press: the second click would confirm the value the panel shows
    next, one nobody has looked at (F-degerler-03). Enter presses it too: the window unbinds
    Enter while a button has focus (same as chrome.press_on_enter users)."""

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if not press_on_enter(self, event):
            super().keyPressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        event.accept()


class SidePanel(QWidget):
    """Source card + value card, then the actions (pinned under the cards; when nothing is
    selected they sit at the bottom, as A's empty state draws them)."""

    def __init__(self, images: PageImages, parent=None) -> None:
        super().__init__(parent)
        m = theme.manager()
        self.setAccessibleName("Kaynak")
        col = QVBoxLayout(self)
        col.setContentsMargins(m.size("s2"), 0, 0, 0)  # + the 4 px splitter handle = A's s3
        col.setSpacing(m.size("s3"))
        cards = QWidget()
        stack = QVBoxLayout(cards)
        stack.setContentsMargins(0, 0, 0, 0)
        stack.setSpacing(m.size("s3"))
        self.source = SourceCard(images)
        self.value = ValueCard()
        stack.addWidget(self.source)
        stack.addWidget(self.value)
        self.stack = stack
        stack.addStretch(1)
        self.scroll = _Scroll()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setWidget(cards)
        self.scroll.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        col.addWidget(self.scroll)
        col.addStretch(0)  # index 1: grows only in the blank state
        acts = QVBoxLayout()
        acts.setSpacing(m.size("s2"))
        # One space after the icon: Qt's 4 px icon gap + a space = A's s2 between them
        self.accept_button = _OnceButton(" Onayla")
        self.accept_button.setProperty("action_id", "degerler.onayla")
        self.accept_button.setProperty("variant", "primary")
        self.accept_button.setProperty("sizeVariant", "lg")
        self.read_button = _OnceButton(" Okunanla onayla")
        self.read_button.setProperty("action_id", "degerler.okunanla_onayla")
        self.read_button.hide()  # only for a value with a suggestion that differs from the read
        self.type_button = _OnceButton(" Elle yaz")
        self.type_button.setProperty("action_id", "degerler.elle_yaz")
        self.variant_button = _OnceButton(" Yeni kutu çiz")
        self.variant_button.setProperty("action_id", "degerler.varyant")
        self.secondary = QWidget()
        pair = QHBoxLayout(self.secondary)
        pair.setContentsMargins(0, 0, 0, 0)
        pair.setSpacing(m.size("s2"))
        pair.addWidget(self.type_button, 1)
        pair.addWidget(self.variant_button, 1)
        # the two approvals share a row at 100 %; at larger text they stack and the second
        # row of buttons follows the cards, so the pinned group is not taller than before
        self._large = False
        self._blank = True
        self._unreadable = False
        self.approve = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.approve.setSpacing(m.size("s2"))
        self.approve.addWidget(self.accept_button, 1)
        self.approve.addWidget(self.read_button, 1)
        acts.addLayout(self.approve)
        acts.addWidget(self.secondary)
        self.acts = acts
        col.addLayout(acts)
        self.card_scroll = CardScroll(self.scroll, self.accept_button)
        col.addStretch(1)  # index 3: grows in the normal state
        self._icons = (("accept_button", "check", "text-on-accent"),
                       ("read_button", "check", "icon"), ("type_button", "pencil", "icon"),
                       ("variant_button", "square", "icon"))
        self.accept_button.setToolTip("Onayla (Enter)")
        self.read_button.setToolTip("Okunanla onayla (Shift+Enter)")
        self.type_button.setToolTip("Elle yaz (F2)")
        self.variant_button.setToolTip("Yeni kutu çiz (V)")
        for button in (self.accept_button, self.read_button, self.type_button,
                       self.variant_button):
            button.setAccessibleName(button.toolTip())
        theme.follow(self, self._restyle, "degerler-side")
        self.setMinimumWidth(240 + m.size("s3"))

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(SIDE_W + theme.manager().size("s2"), super().sizeHint().height())

    def _restyle(self) -> None:
        m = theme.manager()
        for name, icon, role in self._icons:
            button: QPushButton = getattr(self, name)
            if name == "type_button" and self._unreadable:
                role = "text-on-accent"
            button.setIcon(make_icon(icon, role, m.size("icon-sm")))
        self.accept_button.setMinimumHeight(m.size("lg-h"))
        self.read_button.setMinimumHeight(m.size("lg-h"))
        self._place_read_button(m.text_scale() > 100)
        self.value.split_readings(self.stack if m.text_scale() > 100 else None)

    def _place_read_button(self, large_text: bool) -> None:
        """At larger text the two approvals' labels do not fit side by side: they stack, both
        pinned and visible. Elle yaz and Yeni kutu çiz then follow the cards (a third pinned
        row would leave no room for a whole card); with nothing selected they stay pinned."""
        self._large = large_text
        self.approve.setDirection(QBoxLayout.Direction.TopToBottom if large_text
                                  else QBoxLayout.Direction.LeftToRight)
        self._place_secondary()

    def _place_secondary(self) -> None:
        in_cards = self.stack.indexOf(self.secondary) >= 0
        want = self._large and not self._blank
        if want != in_cards:
            if want:
                self.acts.removeWidget(self.secondary)
                self.stack.insertWidget(self.stack.count() - 1, self.secondary)
            else:
                self.stack.removeWidget(self.secondary)
                self.acts.addWidget(self.secondary)
        self.relayout()

    def set_blank(self, blank: bool) -> None:
        layout = self.layout()
        self._blank = blank
        self._place_secondary()
        layout.setStretch(0, 1 if blank else 0)  # blank: the card on top, actions at the bottom
        layout.setStretch(1, 0)
        layout.setStretch(3, 0 if blank else 1)
        self.value.setVisible(not blank)
        self.value.sync_readings()
        self.relayout()

    def relayout(self) -> None:
        """The cards changed height: let the scroll area take their new size."""
        self.scroll.widget().adjustSize()
        self.scroll.updateGeometry()
        self.layout().invalidate()

    def set_actions(self, accept: bool, type_: bool, variant: bool, dual: bool = False,
                    unreadable: bool = False) -> None:
        """`dual`: the value has a suggestion and a different read text, so there are two
        approvals (the first, highlighted, stores the suggestion). `unreadable` (D-6): nothing
        was read, so there is nothing to approve: "Elle yaz" is the main button and Onayla is
        hidden (Enter still opens the editor)."""
        if unreadable != self._unreadable:
            self._unreadable = unreadable
            m = theme.manager()
            self.type_button.setProperty("variant", "primary" if unreadable else None)
            self.type_button.setProperty("sizeVariant", "lg" if unreadable else None)
            self.type_button.setMinimumHeight(m.size("lg-h") if unreadable else 0)
            style = self.type_button.style()
            style.unpolish(self.type_button)
            style.polish(self.type_button)
            self._restyle()
        self.accept_button.setVisible(not unreadable)
        self.accept_button.setText(" Öneriyle onayla" if dual else " Onayla")
        tip = "Öneriyle onayla (Enter)" if dual else "Onayla (Enter)"
        self.accept_button.setToolTip(tip)
        self.accept_button.setAccessibleName(tip)
        self.read_button.setVisible(dual)
        self.read_button.setEnabled(accept and dual)
        self.accept_button.setEnabled(accept)
        self.type_button.setEnabled(type_)
        self.variant_button.setEnabled(variant)
