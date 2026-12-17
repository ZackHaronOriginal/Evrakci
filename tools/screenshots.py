"""Screenshots of every tab with invented demo data (never real documents).

    QT_QPA_PLATFORM=offscreen python tools/screenshots.py OUT_DIR  # README
    QT_QPA_PLATFORM=offscreen python tools/screenshots.py matrix OUT_DIR  # full matrix
    QT_QPA_PLATFORM=offscreen python tools/screenshots.py matrix --allow OUT_DIR  # report only
    QT_QPA_PLATFORM=offscreen python tools/screenshots.py states OUT_DIR  # A's other states
    QT_QPA_PLATFORM=offscreen python tools/screenshots.py grouping OUT_DIR  # content grouping
    QT_QPA_PLATFORM=offscreen python tools/screenshots.py labels OUT_DIR  # label reading, 2x

Builds a throwaway job (fake scanned pages, QR separators, two templates, some values that
need a check) in a temp folder. The matrix mode saves OUT_DIR/<tab>-<theme>-<w>x<h>-<text>.png
for 6 tabs x {light, dark, hc} x {1366x768, 1920x1080} x text {100, 150}; each theme and text
size gets a window built fresh in it (the shots never show a runtime switch). It prints a
clipping report (elided text: drawn "…", text wider than its room, combo boxes against their
edit field, table cells whose text is wider than their column and does not wrap onto rows
tall enough; widgets outside the window or cut by their parent; cards cut by a scroll area's
edge, even with a scroll bar showing; only long lists (tables, lists, thumbnail grids) may
show a part row) and exits 1 when anything is found, unless --allow.

Every window is built with the custom title band (caption buttons included), as on Windows,
so the band the owner approved in A is what is shot on every platform. The shots wait for the
Kontrol thumbnails, so a page is never caught half rendered. `states` shoots A's other states
(empty for every tab, the loupe, the drop overlay, the sample view) at 1366x768 in light, and
`--compare` prints a coarse pixel difference to the matching final-a PNG (A's demo data
differs from this job's, so it is a drift signal, not a pass mark).
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))

from fakes import empty_page, make_pdf, qr_page, text_page  # noqa: E402
from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QAbstractButton,
    QAbstractItemView,
    QAbstractScrollArea,
    QApplication,
    QComboBox,
    QLabel,
    QStyle,
    QStyleOptionComboBox,
    QToolButton,
    QWidget,
)

from evrakci.app import configure_application  # noqa: E402
from evrakci.pipeline.cuts import record_values  # noqa: E402
from evrakci.pipeline.store import JobStore  # noqa: E402
from evrakci.pipeline.templates.model import Section  # noqa: E402
from evrakci.pipeline.templates.store import TemplateStore  # noqa: E402
from evrakci.pipeline.templates.values import SectionReading, VariableValue  # noqa: E402
from evrakci.ui import theme, titlebar  # noqa: E402
from evrakci.ui.main_window import TAB_NAMES, MainWindow  # noqa: E402

A_PNG = Path(__file__).resolve().parents[1] / "docs/ui-goal/mockups/final-a/png"

SLUGS = ["yukle", "kontrol", "sablonlar", "degerler", "disa-aktar", "rehber"]


def build(root: Path) -> MainWindow:
    root.mkdir(parents=True, exist_ok=True)
    pages = [text_page("A"), text_page(), text_page(), qr_page(), text_page("B"), text_page(),
             text_page(), empty_page(), text_page("C"), text_page(), text_page("D"),
             qr_page(), text_page("E"), text_page(), text_page()]
    pdf = make_pdf(root / "tarama-2026-11-04-0912.pdf", pages)
    pdf2 = make_pdf(root / "tarama-2026-11-04-1047.pdf", [text_page("F"), text_page()])
    store = JobStore(root / "jobs")
    templates = TemplateStore(root / "tpl")
    template = templates.create("Kapasite Raporu")
    sicil = template.add_variable("Sicil_No", required=True)
    firma = template.add_variable("Firma_Adi")
    template.add_section("Sicil_No", Section(1, (20, 30, 90, 42)))
    template.add_section("Firma_Adi", Section(1, (20, 50, 140, 62)))
    template.set_pattern("{Sicil_No}_{Firma_Adi}")
    templates.save(template)
    other = templates.create("Faaliyet Belgesi")
    other.add_variable("Sicil_No", required=True)
    templates.save(other)

    job = store.create_job("Kasım 2026 kapasite raporları", [pdf])  # A's demo job
    store.create_job("Ekim 2026 – Faaliyet belgeleri", [pdf2])
    window = MainWindow(store, templates, settings_path=root / "ayar.json")
    window.yukle.open_job(store.load(job.id))  # read in a worker: wait for the swap
    deadline = time.monotonic() + 30
    while window.controller() is None and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    ctl = window.controller()
    ids = ctl.job.ordered_page_ids()
    ctl.apply_template(ids, template.id)
    names = ["Ege Kalıp San. Ltd.", "Akçay Tekstil San. ve Tic. Ltd. Şti.", "Doğan Tekstil Ltd."]
    for n, doc in enumerate(ctl.documents()):
        if n == 1:
            values = {sicil.key: VariableValue("48Z13", 0.41, 0, True, "48213", (
                SectionReading(0, "48Z13", 0.41), SectionReading(1, "48213", 0.55)), False),
                      firma.key: VariableValue(names[1], 0.9, 0, False)}
        else:
            values = {sicil.key: VariableValue(f"4819{n}", 0.95, 0, False),
                      firma.key: VariableValue(names[n % 3], 0.92, 0, False)}
        record_values(ctl.job, doc, template.id, values)
    ctl.job_changed.emit()
    return window


THEMES = ("light", "dark", "hc")
SIZES = ((1366, 768), (1920, 1080))
TEXTS = (100, 150)
ELLIPSES = ("…", "...")


def _settle(app: QApplication, rounds: int = 30, window: QWidget | None = None) -> None:
    """Spin the event loop; with `window`, also wait (up to 5 s) until its thumbnails are
    rendered, so a shot never shows a page still loading."""
    import time

    for _ in range(rounds):
        app.processEvents()
    service = getattr(window, "thumbnails", None)
    if service is None:
        return
    deadline = time.monotonic() + 5
    while not service.idle() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    for _ in range(rounds):
        app.processEvents()


def _shown_text(w: QWidget) -> tuple[str, str, int | None] | None:
    """(full text, text as drawn, room in px or None when the widget elides by itself) of a
    one-line text widget, else None."""
    if isinstance(w, QComboBox):
        option = QStyleOptionComboBox()
        w.initStyleOption(option)
        field = w.style().subControlRect(QStyle.ComplexControl.CC_ComboBox, option,
                                         QStyle.SubControl.SC_ComboBoxEditField, w)
        return w.currentText(), w.currentText(), field.width()
    if hasattr(w, "displayed_text") and hasattr(w, "is_elided"):  # ElidedLabel, KeyHintButton
        full = w.full_text() if hasattr(w, "full_text") else w.text()
        return full, w.displayed_text() if w.is_elided() else full, None
    if (isinstance(w, QToolButton)
            and w.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonIconOnly):
        return None  # its text is a name (tooltip, line-edit action), never drawn
    if isinstance(w, (QLabel, QAbstractButton)):
        if isinstance(w, QLabel) and w.wordWrap():
            return None
        text = w.text().replace("&", "")
        return text, text, w.contentsRect().width()
    return None


def _scrolled(widget: QWidget) -> bool:
    """True inside a scroll area's viewport: scrolled out of view is not clipped."""
    parent = widget.parentWidget()
    while parent is not None:
        if isinstance(parent, QAbstractScrollArea) and parent.viewport().isAncestorOf(widget):
            return True
        parent = parent.parentWidget()
    return False


def _cells(view: QAbstractItemView, label: str) -> list[str]:
    """Table cells painted by a delegate whose text is wider than their column (the
    QLabel check cannot see them)."""
    from PySide6.QtWidgets import QTableView

    found: list[str] = []
    model = view.model()
    if model is None or not isinstance(view, QTableView):
        return found
    header = view.horizontalHeader()
    pad = 2 * theme.manager().size("s3")
    metrics = view.fontMetrics()
    first = max(0, view.rowAt(0))
    last = view.rowAt(view.viewport().height() - 1)
    last = model.rowCount() - 1 if last < 0 else last
    for column in range(model.columnCount()):
        if view.isColumnHidden(column):
            continue
        left = header.sectionViewportPosition(column)
        room = header.sectionSize(column) - pad
        if left + header.sectionSize(column) <= 0 or left >= view.viewport().width():
            found.append(f"{label} {type(view).__name__} sütun {column} görünmüyor "
                         "(yana kaydırmak gerekiyor)")
            continue
        for row in range(first, last + 1):
            text = model.data(model.index(row, column))
            if not isinstance(text, str) or not text:
                continue
            need = metrics.horizontalAdvance(text)
            if need > room and _wraps_in_row(view, model.index(row, column), row):
                continue  # broken into lines, and the row is tall enough for all of them
            if need > room:
                found.append(f"{label} {type(view).__name__} hücre ({row}, {column}) "
                             f"kısaltılmış: {text!r} ({need}>{room})")
    return found


def _wraps_in_row(view: QAbstractItemView, index, row: int) -> bool:
    """True when the cell's delegate wraps its text (wrapped_height) and the row is at
    least as tall as the wrapped lines need; a cell that elides is still reported."""
    delegate = view.itemDelegateForIndex(index)
    wrapped = getattr(delegate, "wrapped_height", None)
    if wrapped is None:
        return False
    height = wrapped(index, view.horizontalHeader().sectionSize(index.column()))
    return height is not None and height <= view.rowHeight(row)


def _long_list(area: QAbstractScrollArea) -> bool:
    """Tables, lists and thumbnail grids (every QAbstractItemView: the Yükle and Değerler
    tables, the Dışa Aktar file list, the Kontrol timeline, the loupe strip's lists) are long
    lists: a row cut at their edge is normal list behaviour, not a clipped card."""
    return isinstance(area, QAbstractItemView)


def _cut_by_scroll_edge(w: QWidget) -> bool:
    """A card inside a scroll area that the viewport's edge cuts (part of it showing). Strict:
    a scroll bar does not excuse it (PROPOSALS 1 and 5, approved: a scrolling panel shows
    whole cards only). The viewport's mask counts as its edge (card_scroll.CardScroll trims
    the viewport below the last whole card). Long lists are exempt (_long_list)."""
    if w.property("kind") != "card":
        return False
    parent = w.parentWidget()
    while parent is not None:
        if isinstance(parent, QAbstractScrollArea) and parent.viewport().isAncestorOf(w):
            if _long_list(parent):
                return False
            port = parent.viewport()
            mask = port.mask()
            shown = port.rect() if mask.isEmpty() else mask.boundingRect().intersected(port.rect())
            box = w.rect().translated(w.mapTo(port, w.rect().topLeft()))
            inside = shown.intersected(box)
            return not inside.isEmpty() and inside != box
        parent = parent.parentWidget()
    return False


def clipping(window: QWidget, label: str) -> list[str]:
    """Visible text widgets that are elided ("…" drawn or text wider than its room), table
    cells wider than their column (unless wrapped onto a tall enough row), widgets outside
    the window or cut by their parent, and cards cut by a scroll area's edge, scroll bar or
    not (README §3.3: nothing clipped, nothing elided)."""
    found = []
    bounds = window.rect()
    for w in window.findChildren(QWidget):
        if not w.isVisible() or w.width() <= 0 or w.height() <= 0:
            continue
        name = f"{label} {type(w).__name__}#{w.objectName() or '-'}"
        box = w.rect().translated(w.mapTo(window, w.rect().topLeft()))
        if not bounds.adjusted(-1, -1, 1, 1).contains(box) and not _scrolled(w):
            found.append(f"{name} dışarıda: {box.getRect()}")
        parent = w.parentWidget()
        if (parent is not None and not w.isWindow() and not _scrolled(w)
                and not isinstance(parent, QAbstractScrollArea)
                and not parent.rect().adjusted(-1, -1, 1, 1).contains(QWidget.geometry(w))
                and w.objectName() != "focusRing"):
            found.append(f"{name} kabının dışına taşıyor: {QWidget.geometry(w).getRect()}")
        if _cut_by_scroll_edge(w):
            found.append(f"{name} kaydırma kenarında yarım görünüyor")
        if isinstance(w, QAbstractItemView):
            found += _cells(w, label)
        shown = _shown_text(w)
        if shown is None:
            continue
        full, drawn, room = shown
        if not full or "\n" in full or "<" in full:
            continue
        need = w.fontMetrics().horizontalAdvance(drawn)
        if drawn != full or any(e in drawn and e not in full for e in ELLIPSES):
            found.append(f"{name} kısaltılmış: {full!r} -> {drawn!r}")
        elif room is not None and need > room:
            found.append(f"{name} kısaltılmış: {full!r} ({need}>{room})")
        elif any(drawn.endswith(e) for e in ELLIPSES) and isinstance(w, QLabel):
            found.append(f"{name} '…' ile bitiyor: {drawn!r}")
    return found


def run_matrix(app: QApplication, tmp: Path, out: Path) -> list[str]:
    """Every shot comes from a window built fresh in its theme and text size (no runtime
    switching), resized to each window size; returns the clipping report."""
    manager = theme.manager()
    clipped: list[str] = []
    count = 0
    for text in TEXTS:
        for mode in THEMES:
            manager.set_text_scale(text)
            manager.set_mode(mode)
            _settle(app)
            window = build(tmp / f"{mode}-{text}")
            window.show()
            for width, height in SIZES:
                window.resize(width, height)
                for index, slug in enumerate(SLUGS):
                    window.tabs.setCurrentIndex(index)
                    _settle(app, window=window)
                    name = f"{slug}-{mode}-{width}x{height}-{text}"
                    window.grab().save(str(out / f"{name}.png"))
                    count += 1
                    clipped += clipping(window, name)
            window.close()
            window.deleteLater()
            _settle(app)
    for line in clipped:
        print("KIRPILMA", line)
    print(f"ÖZET: {count} görüntü, {len(clipped)} kırpılma/taşma")
    return clipped


def _difference(ours: Path, theirs: Path) -> float | None:
    """Mean absolute grey-level difference (0-100 %) of two shots scaled to 1366x768/10."""
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QImage

    if not theirs.is_file():
        return None
    size = QSize(137, 77)
    a = QImage(str(ours)).scaled(size).convertToFormat(QImage.Format.Format_Grayscale8)
    b = QImage(str(theirs)).scaled(size).convertToFormat(QImage.Format.Format_Grayscale8)
    total = 0
    for y in range(size.height()):
        for x in range(size.width()):
            total += abs(a.pixelColor(x, y).value() - b.pixelColor(x, y).value())
    return 100 * total / (255 * size.width() * size.height())


def _empty_window(root: Path) -> MainWindow:
    root.mkdir(parents=True, exist_ok=True)
    return MainWindow(JobStore(root / "jobs"), TemplateStore(root / "tpl"),
                      settings_path=root / "ayar.json")


def shoot_print_preview(app: QApplication, window: MainWindow, out: Path, name: str) -> list[str]:
    """"Baskı önizleme" of Dışa Aktar (I-38) over `window`: opened by Ctrl+P's own path (the HTML
    is built in a worker), shot, closed. Returns the clipping report of the dialog."""
    window.tabs.setCurrentIndex(SLUGS.index("disa-aktar"))
    _settle(app, window=window)
    screen = window.disa_aktar
    screen.print_index()
    deadline = time.monotonic() + 10
    while screen._preview is None and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    dialog = screen._preview
    _settle(app)
    dialog.grab().save(str(out / f"{name}.png"))
    found = clipping(dialog, name)
    dialog.close()
    _settle(app)
    return found


def run_states(app: QApplication, tmp: Path, out: Path, compare: bool) -> list[str]:
    """A's other states at 1366x768, light, 100 %: empty for every tab, Kontrol's loupe,
    Yükle's drop overlay and Değerler' sample view. Returns the clipping report."""
    manager = theme.manager()
    manager.set_text_scale(100)
    manager.set_mode("light")
    _settle(app)
    clipped: list[str] = []
    shots: list[tuple[str, str]] = []  # (our name, A's png name)
    window = _empty_window(tmp / "empty")
    window.resize(1366, 768)
    window.show()
    for index, slug in enumerate(SLUGS):
        window.tabs.setCurrentIndex(index)
        _settle(app, window=window)
        name = f"{slug}-empty-light"
        window.grab().save(str(out / f"{name}.png"))
        clipped += clipping(window, name)
        shots.append((name, f"{slug}-empty-light.png"))
    window.close()
    window.deleteLater()
    window = build(tmp / "states")
    window.resize(1366, 768)
    window.show()
    window.tabs.setCurrentIndex(SLUGS.index("kontrol"))
    _settle(app, window=window)
    window.kontrol.open_loupe(0)
    _settle(app, window=window)
    window.grab().save(str(out / "kontrol-loupe-light.png"))
    clipped += clipping(window, "kontrol-loupe-light")
    shots.append(("kontrol-loupe-light", "kontrol-loupe-light.png"))
    window.kontrol.loupe().close_loupe()
    window.tabs.setCurrentIndex(SLUGS.index("yukle"))
    _settle(app, window=window)
    pdfs = sorted((tmp / "states").glob("*.pdf"))
    window.yukle.overlay.show_drop(pdfs, window.controller().job.name)
    window.yukle.overlay.place()
    window.yukle.overlay.show()
    _settle(app, window=window)
    window.grab().save(str(out / "yukle-drop-light.png"))
    shots.append(("yukle-drop-light", "yukle-drop-light.png"))
    window.yukle.overlay.hide()
    window.tabs.setCurrentIndex(SLUGS.index("degerler"))
    _settle(app, window=window)
    window.degerler.set_view("ornek")
    _settle(app, window=window)
    window.grab().save(str(out / "degerler-ornek-light.png"))
    clipped += clipping(window, "degerler-ornek-light")
    shots.append(("degerler-ornek-light", "degerler-ornek-light.png"))
    clipped += shoot_print_preview(app, window, out, "disa-aktar-onizleme-light")
    shots.append(("disa-aktar-onizleme-light", "disa-aktar-onizleme-light.png"))
    window.close()
    window.deleteLater()
    _settle(app)
    if compare:
        for ours, theirs in shots:
            diff = _difference(out / f"{ours}.png", A_PNG / theirs)
            print("FARK", ours, "—" if diff is None else f"%{diff:.1f}", theirs)
    for line in clipped:
        print("KIRPILMA", line)
    print(f"ÖZET: {len(shots)} durum görüntüsü, {len(clipped)} kırpılma/taşma")
    return clipped


GROUPING_TEXTS = ["48210", "48210", "48210", "48216", "77001", "77001", "52100", "52109", "52100"]


class _ScriptedEngine:
    """Reads the given texts in order, one per region read (a page is one read)."""

    def __init__(self, texts) -> None:
        self.texts = list(texts)

    def available(self):
        return None

    def read_region(self, _image):
        from evrakci.pipeline.ocr.engine import Reading

        return Reading(self.texts.pop(0), 0.95)


def run_grouping(app: QApplication, tmp: Path, out: Path) -> None:
    """Content grouping (invented pages and numbers): the Şablonlar settings, the "Değere göre
    böl" dialog with its summary, Kontrol's timeline with a value cut and an uncertain mark, and
    Değerler with the vote line. 1366x768, light, 100 %."""
    manager = theme.manager()
    manager.set_text_scale(100)
    manager.set_mode("light")
    root = tmp / "grouping"
    root.mkdir()
    pdf = make_pdf(root / "tarama-2026-11-05-0900.pdf",
                   [text_page(c) for c in "ABCDEFGHI"])
    store = JobStore(root / "jobs")
    templates = TemplateStore(root / "tpl")
    template = templates.create("Faaliyet Belgesi")
    sicil = template.add_variable("Sicil_No", required=True)
    template.add_section("Sicil_No", Section(1, (20, 30, 90, 42)))
    template.set_group_key("Sicil_No", True)
    template.add_equivalent("LİMİTED ŞİRKETİ", "LTD. ŞTİ.")
    template.add_equivalent("VERGİ NO:", "")
    template.set_pattern("{Sicil_No}")
    templates.save(template)
    job = store.create_job("Kasım 2026 faaliyet belgeleri", [pdf])
    window = MainWindow(store, templates, settings_path=root / "ayar.json")
    window.resize(1366, 768)
    window.show()
    window.yukle.open_job(store.load(job.id))
    deadline = time.monotonic() + 30
    while window.controller() is None and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    ctl = window.controller()

    window.tabs.setCurrentIndex(SLUGS.index("sablonlar"))
    _settle(app, window=window)
    window.sablon.open_template(template.id)
    _settle(app, window=window)
    window.sablon.select_variable("Sicil_No")
    _settle(app, window=window)
    dialog = window.sablon.side.grouping
    dialog.show()
    _settle(app)
    dialog.grab().save(str(out / "sablonlar-gruplama.png"))
    dialog.hide()
    window.grab().save(str(out / "sablonlar-anahtar.png"))

    window.tabs.setCurrentIndex(SLUGS.index("kontrol"))
    _settle(app, window=window)
    from evrakci.ui.kontrol_group import GroupDialog

    group = GroupDialog(ctl, {template.id: template}, ctl.job.ordered_page_ids(), template.id,
                        lambda: _ScriptedEngine(GROUPING_TEXTS), window.kontrol)
    group.show()
    group.read.click()
    deadline = time.monotonic() + 30
    while (group.running() or group.plan is None) and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    _settle(app)
    group.grab().save(str(out / "kontrol-bol-diyalog.png"))
    group.apply.click()
    _settle(app, window=window)
    window.grab().save(str(out / "kontrol-deger-kesimi.png"))

    window.tabs.setCurrentIndex(SLUGS.index("degerler"))
    _settle(app, window=window)
    window.degerler.select_value(1, sicil.key)
    _settle(app, window=window)
    window.grab().save(str(out / "degerler-oylama.png"))
    window.close()
    window.deleteLater()
    _settle(app)
    for name in ("sablonlar-gruplama", "sablonlar-anahtar", "kontrol-bol-diyalog",
                 "kontrol-deger-kesimi", "degerler-oylama"):
        print(out / f"{name}.png")


LABEL_PX = (300, 380, 520, 440)  # the label's words on the example page, 300 dpi


class _LabelEngine:
    """Finds the label at LABEL_PX and reads every crop as the same invented firm name."""

    name = "sahte"

    def available(self):
        return None

    def read_page(self, _image):
        from evrakci.pipeline.ocr.engine import Word

        return [Word("Ünvanı", LABEL_PX, 0.95)]

    def read_region(self, _image):
        from evrakci.pipeline.ocr.engine import Reading

        return Reading("Örnek Ticaret Ltd. Şti.", 0.95)


def _label_page():
    """A page with a label ("Ünvanı") and the value beside it, drawn at LABEL_PX."""
    from PIL import Image, ImageDraw, ImageFont

    page = Image.new("L", (2480, 3508), 255)  # A4 at 300 dpi
    draw = ImageDraw.Draw(page)
    font = ImageFont.truetype("DejaVuSans.ttf", 44)
    draw.text((LABEL_PX[0], LABEL_PX[1] - 4), "Ünvanı", fill=0, font=font)
    draw.text((LABEL_PX[2] + 40, LABEL_PX[1] - 4), "Örnek Ticaret Ltd. Şti.", fill=0, font=font)
    for row in range(6):
        top = 700 + row * 80
        draw.rectangle((300, top, 2100 - (row % 3) * 300, top + 24), fill=30)
    return page


def run_labels(app: QApplication, tmp: Path, out: Path) -> None:
    """Label reading (invented data), saved at twice the pixel density: Şablonlar with
    "Etikete göre bul" on, a "Dene" result with the found label and the value range, the
    shared label list dialog and the Gruplama… dialog with "Kaldırılacak ekler". 1366x768,
    light, 100 %."""
    manager = theme.manager()
    manager.set_text_scale(100)
    manager.set_mode("light")
    root = tmp / "labels"
    root.mkdir()
    pdf = make_pdf(root / "tarama-2026-11-05-0900.pdf", [_label_page(), _label_page()], dpi=300)
    store = JobStore(root / "jobs")
    templates = TemplateStore(root / "tpl")
    template = templates.create("Faaliyet Belgesi")
    template.add_variable("Firma_Unvani", required=True)
    template.add_variable("Sicil_No")
    template.add_suffix("ŞUBESİ")
    template.add_suffix("LTD. ŞTİ.")
    templates.save(template)
    templates.label_lists().create("Ünvanlar", "Ünvan", ("Ünvanı", "Şube ünvanı", "Ticaret ünvanı"))
    job = store.create_job("Kasım 2026 faaliyet belgeleri", [pdf])
    window = MainWindow(store, templates, settings_path=root / "ayar.json")
    window.sablon.engine = _LabelEngine
    window.resize(1366, 768)
    window.show()
    window.yukle.open_job(store.load(job.id))
    deadline = time.monotonic() + 30
    while window.controller() is None and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)

    def wait_read() -> None:
        screen = window.sablon
        end = time.monotonic() + 30
        while (screen._read_task is not None or screen._read_timer.isActive()) \
                and time.monotonic() < end:
            QApplication.processEvents()
            time.sleep(0.01)
        _settle(app, window=window)

    def shoot(widget: QWidget, name: str) -> None:
        # The window is shot at twice the pixel density (devicePixelRatio 2).
        size = widget.size() * 2
        image = QImage(size, QImage.Format.Format_ARGB32)
        image.setDevicePixelRatio(2.0)
        image.fill(Qt.GlobalColor.white)
        painter = QPainter(image)
        widget.render(painter, QPoint(0, 0))
        painter.end()
        image.save(str(out / f"{name}.png"))
        print(out / f"{name}.png")

    window.tabs.setCurrentIndex(SLUGS.index("sablonlar"))
    _settle(app, window=window)
    screen = window.sablon
    screen.open_template(template.id)
    wait_read()
    screen.select_variable("Firma_Unvani")
    screen.set_example(1)
    screen.add_box((20.0, 30.0, 80.0, 40.0))
    wait_read()
    screen.side.label_mode.setChecked(True)
    screen.side.label.labels.setPlainText("Ünvanı")
    screen.side.label.labels.editingFinished.emit()
    wait_read()
    screen.side.label.right.click()
    wait_read()
    from PySide6.QtWidgets import QScrollArea

    for area in screen.side.findChildren(QScrollArea):
        area.ensureWidgetVisible(screen.side.label.sensitive)
    _settle(app, window=window)
    shoot(window, "sablonlar-etiket")

    dialog = screen.label_dialog
    dialog.show_list(templates.label_lists().get("Ünvanlar"))
    dialog.show()
    _settle(app)
    shoot(dialog, "etiket-listesi")
    dialog.hide()

    group = screen.side.grouping
    group.show()
    _settle(app)
    shoot(group, "sablonlar-gruplama-ekler")
    group.hide()
    window.close()
    window.deleteLater()
    _settle(app)


def force_custom_frame() -> None:
    """The custom title band with its caption buttons on every platform (README §3.3: the
    band the owner approved in A, which the Linux build would otherwise replace with the
    system one). Only for this tool's own run; importing the module changes nothing."""
    import evrakci.ui.main_window as main_window

    titlebar.use_custom_frame = main_window.use_custom_frame = lambda _prefs=None: True


def main() -> int:
    force_custom_frame()
    flags = {a for a in sys.argv[1:]
             if a.startswith("--") or a in ("matrix", "states", "grouping", "labels")}
    args = [a for a in sys.argv[1:] if a not in flags]
    matrix = bool(flags & {"--matrix", "matrix"})
    out = Path(args[0] if args else "docs/screenshots")
    out.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication(sys.argv)
    configure_application(app)
    with tempfile.TemporaryDirectory() as tmp:
        if flags & {"labels", "--labels"}:
            run_labels(app, Path(tmp), out)
            return 0
        if flags & {"grouping", "--grouping"}:
            run_grouping(app, Path(tmp), out)
            return 0
        if flags & {"states", "--states"}:
            clipped = run_states(app, Path(tmp), out, "--compare" in flags)
            return 0 if not clipped or "--allow" in flags else 1
        if matrix:
            clipped = run_matrix(app, Path(tmp), out)
            if "--compare" in flags:
                for slug in SLUGS:
                    ours = out / f"{slug}-light-1366x768-100.png"
                    diff = _difference(ours, A_PNG / f"{slug}-light.png")
                    print("FARK", ours.name, "—" if diff is None else f"%{diff:.1f}")
            return 0 if not clipped or "--allow" in flags else 1
        root = Path(tmp) / "readme"
        root.mkdir()
        window = build(root)
        window.resize(1366, 768)
        window.show()
        for index, slug in enumerate(SLUGS):
            window.tabs.setCurrentIndex(index)
            _settle(app, window=window)
            window.grab().save(str(out / f"{slug}.png"))
            print(out / f"{slug}.png", TAB_NAMES[index])
        window.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
