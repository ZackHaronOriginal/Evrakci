import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")  # window tests run without a screen

import gc

import pytest

from evrakci.pipeline.ocr.tesseract import TesseractEngine


@pytest.fixture(autouse=True)
def _private_ui_settings(tmp_path, monkeypatch):
    """Every test gets its own window-settings file (prefs.default_settings_file), so no test
    reads or writes the real ~/.config/Evrakçı/Evrakçı.ini and one run cannot leak column
    widths, geometry or the last tab into the next."""
    monkeypatch.setenv("EVRAKCI_UI_AYARLAR", str(tmp_path / "ui-ayarlar.ini"))


@pytest.fixture(autouse=True)
def _one_reader(monkeypatch):
    """Pages are read one at a time unless a test asks for more: many fake engines answer in a
    fixed order, and the tests must not depend on the computer's processors."""
    monkeypatch.setattr("evrakci.pipeline.readers.processors", lambda: 1)


def _look():
    from PySide6.QtWidgets import QApplication

    from evrakci.ui import theme

    app = QApplication.instance() or QApplication([])
    return theme.manager(), app


def _snapshot(manager, app):
    return (manager._app, app.font(), app.palette(), app.styleSheet(), app.applicationName(),
            app.desktopFileName())


def _restore(manager, app, saved) -> None:
    if _snapshot(manager, app) == saved:
        return  # nothing changed the application's look
    app.processEvents()  # the last test's windows finish closing before the look changes
    manager._app, font, palette, sheet, name, desktop = saved
    app.setFont(font)
    app.setPalette(palette)
    app.setStyleSheet(sheet)
    app.setApplicationName(name)
    app.setDesktopFileName(desktop)
    app.processEvents()


@pytest.fixture(autouse=True, scope="module")
def _app_look_stays_in_its_module():
    """A test that calls evrakci.app.configure_application (or builds the real window, as the
    shortcut audit does) binds the theme manager to the QApplication and installs Inter, the
    palette and the style sheet on it. Without this, every later module measures the panels in
    that look and every text-size change re-applies it (the Değerler side-panel scroll test
    failed in full runs only). The look is put back when the module ends."""
    manager, app = _look()
    saved = _snapshot(manager, app)
    yield
    _restore(manager, app, saved)


@pytest.fixture(autouse=True, scope="module")
def _gc_state_stays_in_its_module():
    """The first job, task or configure_application of a run turns the cycle collector off and
    starts the window-thread timer (ui/gc_guard.py). Put the state of the module's start back at
    its end, so no test depends on which module ran before it."""
    from evrakci.ui import gc_guard

    was_enabled = gc.isenabled()
    was_installed = gc_guard.installed()
    yield
    if not was_installed and gc_guard.installed():
        gc_guard.uninstall(enable=was_enabled)
    elif not was_installed and gc.isenabled() != was_enabled:
        gc.enable() if was_enabled else gc.disable()


@pytest.fixture
def real_look():
    """The application as the real start-up sets it up (evrakci.app.configure_application:
    Inter, palette, style sheet), for one test; the plain test look comes back afterwards."""
    from evrakci import app as start_up

    manager, app = _look()
    saved = _snapshot(manager, app)
    start_up.configure_application(app)
    yield app
    _restore(manager, app, saved)


MODAL_ANSWERED = "evrakci_test_modal_answered"  # QApplication property: a helper answers dialogs


def _modal_text(args) -> str:
    texts = [a for a in args[1:] if isinstance(a, str)]  # (parent, title, text, ...)
    return " | ".join(texts) or "(no text)"


@pytest.fixture(autouse=True)
def _no_stray_modal_dialogs(monkeypatch):
    """A modal dialog nobody answers blocks the run for ever (it hung Windows CI in
    MainWindow.closeEvent). QMessageBox's static helpers and QDialog.exec/QMessageBox.exec raise
    instead, unless the test patches them itself (its own monkeypatch wins) or answers dialogs
    through tests/ui/contract_helpers (on_modal / watchdog set MODAL_ANSWERED on the app)."""
    from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

    def answered() -> bool:
        app = QApplication.instance()
        return bool(app is not None and app.property(MODAL_ANSWERED))

    def guard_static(name):
        original = getattr(QMessageBox, name)

        def guarded(*args, **kwargs):
            if answered():
                return original(*args, **kwargs)
            raise AssertionError(f"unexpected modal dialog in a test: {_modal_text(args)}")

        return staticmethod(guarded)

    for name in ("question", "warning", "information", "critical"):
        monkeypatch.setattr(QMessageBox, name, guard_static(name))
    for cls in (QDialog, QMessageBox):
        original_exec = cls.exec

        def guarded_exec(self, *args, _original=original_exec, **kwargs):
            if answered():
                return _original(self, *args, **kwargs)
            text = getattr(self, "text", lambda: "")() or self.windowTitle()
            what = text or type(self).__name__
            raise AssertionError(f"unexpected modal dialog in a test: {what}")

        monkeypatch.setattr(cls, "exec", guarded_exec)


def _tesseract_missing() -> str | None:
    return TesseractEngine().available()


needs_tesseract = pytest.mark.skipif(
    _tesseract_missing() is not None, reason="Tesseract (tur) kurulu değil"
)


# -- Tesseract generation: does the sensitive-area graft work here? -----------------------------
# textlayer._graft takes OCRmyPDF's "/OCR-" text form XObject from the whitened copy. With
# Tesseract 4 (Ubuntu 22.04's 4.1.1) that never succeeds, so the app falls back safely: the page
# gets no text layer and is listed in `withheld`. Tests that expect the graft to work therefore
# branch on GRAFT_EXPECTED: Tesseract 5+ keeps the full expectations, Tesseract 4 asserts the
# fallback (the page is withheld, has no OCR words, and the secret is still absent).
#
# To check the Tesseract 4 branch on a machine that has Tesseract 5, set
#     EVRAKCI_TEST_TESSERACT_MAJOR=4
# The helper then reports major 4 and the autouse fixture below makes textlayer._graft raise
# ValueError, as it does on real Tesseract 4.

_TESSERACT_MAJOR_ENV = "EVRAKCI_TEST_TESSERACT_MAJOR"


def _detect_tesseract_major() -> int:
    forced = os.environ.get(_TESSERACT_MAJOR_ENV, "").strip()
    if forced:
        return int(forced)
    import re
    import subprocess

    from evrakci.pipeline.ocr.tesseract import find_tesseract

    binary = find_tesseract()
    if binary is None:
        return 0
    try:
        out = subprocess.run([str(binary), "--version"], capture_output=True, timeout=30,
                             encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return 0
    # "tesseract 4.1.1" and "tesseract v5.3.0-..." (the version may go to stderr)
    found = re.search(r"tesseract\s+v?(\d+)", out.stdout + "\n" + out.stderr, re.IGNORECASE)
    return int(found.group(1)) if found else 0


_major_cache: list[int] = []


def tesseract_major() -> int:
    """Major version of the installed Tesseract (0 when absent or unreadable); cached."""
    if not _major_cache:
        _major_cache.append(_detect_tesseract_major())
    return _major_cache[0]


GRAFT_EXPECTED = tesseract_major() >= 5


@pytest.fixture(autouse=True)
def _simulated_tesseract_4_cannot_graft(monkeypatch):
    """With EVRAKCI_TEST_TESSERACT_MAJOR below 5, textlayer._graft fails like on Tesseract 4."""
    forced = os.environ.get(_TESSERACT_MAJOR_ENV, "").strip()
    if forced and int(forced) < 5:
        from evrakci.pipeline.ocr import textlayer

        def cannot_graft(*args, **kwargs):
            raise ValueError("simulated Tesseract 4: no OCR text form XObject to graft")

        monkeypatch.setattr(textlayer, "_graft", cannot_graft)


def _rapidocr_missing() -> str | None:
    try:
        from evrakci.pipeline.ocr.rapid import RapidOcrEngine
    except ImportError:
        return "rapidocr yok"
    return RapidOcrEngine(download=False).available()


needs_rapidocr = pytest.mark.skipif(
    _rapidocr_missing() is not None, reason="RapidOCR veya modelleri yok"
)
