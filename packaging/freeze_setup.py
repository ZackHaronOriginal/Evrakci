"""cx_Freeze folder build: evrakci (console) and evrakci-arayuz (window).

Run through packaging/build.py, which stages licences and bundled tools first.
"""

import sys
from pathlib import Path

from cx_Freeze import Executable, setup
from cx_Freeze.hooks import unused_modules

# OCRmyPDF imports unittest.mock at run time, but cx_Freeze leaves unittest out by default.
unused_modules.DEFAULT_EXCLUDES.discard("unittest")

HERE = Path(__file__).resolve().parent
STAGE = HERE / "stage"
sys.path.insert(0, str(HERE.parent / "src"))

from evrakci import __version__  # noqa: E402

# Qt parts the app never uses; leaving them out keeps the install small.
UNUSED_QT = [
    f"PySide6.{name}"
    for name in (
        "Qt3DAnimation Qt3DCore Qt3DExtras Qt3DInput Qt3DLogic Qt3DRender QtBluetooth "
        "QtCanvasPainter QtCharts QtDataVisualization QtDesigner QtGraphs QtGraphsWidgets "
        "QtHelp QtHttpServer QtLabsStyleKit QtLocation QtMultimedia QtMultimediaWidgets "
        "QtNetworkAuth QtNfc QtPdf QtPdfWidgets QtPositioning QtQml QtQmlFeatures QtQuick "
        "QtQuick3D QtQuickControls2 QtQuickTest QtQuickWidgets QtRemoteObjects QtScxml "
        "QtSensors QtSerialBus QtSerialPort QtSpatialAudio QtSql QtStateMachine QtTest "
        "QtTextToSpeech QtUiTools QtWebChannel QtWebEngineCore QtWebEngineQuick "
        "QtWebEngineWidgets QtWebSockets QtWebView QtXml"
    ).split()
]

sys.path.insert(0, str(HERE))
from layout import freeze_include_files  # noqa: E402

# Tesseract is added after the freeze (layout.AFTER_FREEZE), never scanned by cx_Freeze.
include_files = freeze_include_files(STAGE)
# The Rehber tab shows the scanning guide.
include_files.append((str(HERE.parent / "docs" / "tarama-rehberi.md"), "docs/tarama-rehberi.md"))

# Inter (fonts.py looks in lib/evrakci/ui/assets/fonts of the folder build).
include_files.append((str(HERE.parent / "src" / "evrakci" / "ui" / "assets" / "fonts"),
                      "lib/evrakci/ui/assets/fonts"))

# Qt's own Turkish texts (OK / Cancel / Yes / No in Qt's dialogs): app.install_qt_translation
# loads qtbase_tr.qm from the translations folder of the PySide6 package; a missing file fails
# the build (layout.qt_translation_entry).
import PySide6  # noqa: E402
from layout import qt_translation_entry  # noqa: E402
from PySide6.QtCore import QLibraryInfo  # noqa: E402

include_files.append(qt_translation_entry(
    Path(PySide6.__file__).parent,
    Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath))))

setup(
    name="Evrakci",
    version=__version__.split("+")[0],
    description="Evrakçı",
    options={
        "build_exe": {
            "packages": [
                "evrakci",
                "ocrmypdf",
                "pikepdf",
                "pypdfium2",
                "zxingcpp",
                "numpy",  # templates.locate reads label positions with it
                "segno",
                "openpyxl",
                "platformdirs",
                "cryptography",
                "_cffi_backend",
                "unittest",  # OCRmyPDF imports unittest.mock at run time
            ],
            # QtSvg paints the icon set (LGPL, like the rest of Qt).
            "includes": ["PySide6.QtCore", "PySide6.QtGui", "PySide6.QtWidgets", "PySide6.QtSvg",
                         "unittest.mock"],
            # readline and dbm.gnu link GNU Readline and GDBM (GPL-3.0), which must not ship;
            # curses is unused and would bring ncurses.
            "excludes": [
                "tkinter", "readline", "curses", "_curses", "dbm.gnu", "_gdbm",
                "pandas", "rapidocr", "onnxruntime", "cv2", *UNUSED_QT,
                # Never needed; only ever picked up from whatever else the build machine has.
                "requests", "urllib3", "certifi", "idna", "yaml", "dotenv",
                "dateutil", "defusedxml",
            ],
            "include_files": include_files,
            "include_msvcr": True,
        }
    },
    executables=[
        Executable(str(HERE / "entry_cli.py"), target_name="evrakci", base="console"),
        Executable(
            str(HERE / "entry_gui.py"),
            target_name="evrakci-arayuz",
            base="gui" if sys.platform == "win32" else "console",
            icon=str(HERE / "evrakci.ico") if sys.platform == "win32" else None,
        ),
    ],
)
