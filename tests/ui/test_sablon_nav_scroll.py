"""The Şablonlar tab's left column scrolls through a variable list longer than the window,
down to the last variable, at the smallest window size (main_window: 1024 x 600)."""
from __future__ import annotations

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication

from evrakci.pipeline.templates.model import Section, Template
from evrakci.ui.sablon_nav import NavPane

COLUMN = (264, 420)  # the left column on a 1024 x 600 window, below the title and tab bars


def _settle(rounds: int = 6) -> None:
    for _ in range(rounds):
        QApplication.processEvents()


def _wheel(widget, notches: int) -> None:
    centre = QPointF(widget.width() / 2, widget.height() / 2)
    QApplication.sendEvent(widget, QWheelEvent(
        centre, widget.mapToGlobal(centre), QPoint(0, 0), QPoint(0, 120 * notches),
        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase, False))


def _template(count: int) -> Template:
    t = Template(id="t", name="Uzun")
    for number in range(1, count + 1):
        t.add_variable(f"Değişken_{number}")
        t.add_section(f"Değişken_{number}", Section(1, (10.0, 10.0, 50.0, 20.0)))
    t.add_section("Değişken_3", Section(1, (10.0, 30.0, 50.0, 40.0)))  # a row with sections
    return t


def _nav(qtbot, count: int = 40) -> NavPane:
    nav = NavPane()
    qtbot.addWidget(nav)
    nav.templates.add_template("t", "Uzun", count)
    nav.templates.fit_height()
    nav.variables.fill(_template(count))
    nav.set_empty(False)
    nav.resize(*COLUMN)
    nav.show()
    _settle()
    return nav


def _row_shown(nav: NavPane, item) -> bool:
    """The row is inside the viewport and not under the mask."""
    tree, port = nav.variables, nav.viewport()
    rect = tree.visualItemRect(item)
    box = rect.translated(tree.viewport().mapTo(port, QPoint(0, 0)))
    mask = port.mask()
    shown = port.rect() if mask.isEmpty() else mask.boundingRect().intersected(port.rect())
    return shown.contains(box)


def test_the_last_variable_can_be_scrolled_to(qtbot):
    nav = _nav(qtbot)
    last = nav.variables.topLevelItem(nav.variables.topLevelItemCount() - 1)
    assert nav.variables.height() > nav.viewport().height()  # the list does not fit
    assert not _row_shown(nav, last)
    for _ in range(40):
        _wheel(nav.viewport(), -1)
        _settle(2)
    assert _row_shown(nav, last)
    assert nav.foot.isVisible()


def test_every_variable_is_shown_on_the_way_down(qtbot):
    nav = _nav(qtbot)
    tree = nav.variables
    seen = set()
    for _ in range(40):
        for i in range(tree.topLevelItemCount()):
            if _row_shown(nav, tree.topLevelItem(i)):
                seen.add(i)
        _wheel(nav.viewport(), -1)
        _settle(2)
    assert seen == set(range(tree.topLevelItemCount()))


def test_choosing_a_lower_variable_scrolls_it_into_view(qtbot):
    nav = _nav(qtbot)
    tree = nav.variables
    last = tree.topLevelItem(tree.topLevelItemCount() - 1)
    tree.setFocus()
    tree.setCurrentItem(last)
    _settle()
    assert _row_shown(nav, last)
    first = tree.topLevelItem(0)
    tree.setCurrentItem(first)
    _settle()
    assert _row_shown(nav, first)


def test_a_short_list_still_does_not_scroll(qtbot):
    nav = _nav(qtbot, count=3)
    assert not nav.card_scroll.scrollable()
    assert nav.verticalScrollBar().maximum() == 0
