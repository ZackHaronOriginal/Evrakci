"""Add a searchable Turkish text layer to a PDF, saved as PDF/A-2b without Ghostscript."""

from __future__ import annotations

import logging
import os
import shutil
import tempfile
import threading
from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import ocrmypdf
import pikepdf
import pypdfium2 as pdfium
from ocrmypdf import exceptions

from evrakci.pipeline.ocr import layer_plugin
from evrakci.pipeline.ocr.engine import EngineUnavailable
from evrakci.pipeline.ocr.tesseract import (
    TessData,
    ascii_copy_root,
    ascii_safe_dir,
    default_tessdata,
    find_tesseract,
    prepare_tessdata,
)
from evrakci.pipeline.pdfium_lock import PDFIUM_LOCK
from evrakci.pipeline.readers import default_workers
from evrakci.pipeline.render import DPI

PDFA_FALLBACK_NOTE = "PDF/A doğrulanamadı; normal PDF yazıldı"

# OCRmyPDF logs warnings in English to the console; staff only see our Turkish messages.
logging.getLogger("ocrmypdf").setLevel(logging.ERROR)


@dataclass(frozen=True)
class TextLayerResult:
    path: Path
    pdfa: bool
    note: str | None = None
    # Pages (from 0) left without a text layer because their sensitive areas could not be
    # blanked safely.
    withheld: tuple[int, ...] = ()


Box = tuple[int, int, int, int]
# Per page (from 0): the areas to keep out of the text layer, in pixels of the page as
# displayed at `render.DPI`; None keeps the whole page out.
Blank = Mapping[int, Sequence[Box] | None]


def ascii_temp_dir(
    windows: bool | None = None, current: str | None = None, root: Path | None = None
) -> Path | None:
    """A fresh ASCII temp folder when the user's temp folder has non-ASCII letters (Windows).

    OCRmyPDF passes temp file paths to Tesseract, which cannot open non-ASCII paths on Windows.
    Each run gets its own folder that only this user can open; the caller removes it.
    """
    windows = os.name == "nt" if windows is None else windows
    current = tempfile.gettempdir() if current is None else current
    if not windows or current.isascii():
        return None
    parent = (root or ascii_copy_root()) / "tmp"
    parent.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix="ocr-", dir=parent))


class _Environment:
    """While text-layer calls run: points Tesseract at its data, and puts the Tesseract we found
    first on PATH.

    OCRmyPDF finds Tesseract only through PATH, and the copy bundled with the installed app
    is never on PATH. These variables are process-wide: the first call sets them, the last one
    puts them back, and a call with other language data waits for those running.
    """

    NAMES = ("TESSDATA_PREFIX", "PATH", "TEMP", "TMP")

    def __init__(self) -> None:
        self._changed = threading.Condition()
        self._users = 0
        self._folder: Path | None = None

    @contextmanager
    def use(self, folder: Path | None):
        with self._changed:
            self._changed.wait_for(lambda: not self._users or self._folder == folder)
            if not self._users:
                self._set(folder)
            self._users += 1
        try:
            yield
        finally:
            with self._changed:
                self._users -= 1
                if not self._users:
                    self._put_back()
                    self._changed.notify_all()

    def _set(self, folder: Path | None) -> None:
        self._folder = folder
        self._previous = {name: os.environ.get(name) for name in self.NAMES}
        self._previous_tempdir = tempfile.tempdir
        self._temp = None
        try:
            self._temp = ascii_temp_dir()
            if self._temp is not None:
                os.environ["TEMP"] = os.environ["TMP"] = str(self._temp)
                # Process-wide: other threads also use this folder while OCR runs (harmless).
                tempfile.tempdir = str(self._temp)
            if folder is not None:
                os.environ["TESSDATA_PREFIX"] = str(ascii_safe_dir(folder))
            binary = find_tesseract()
            if binary is not None:
                os.environ["PATH"] = os.pathsep.join(
                    [str(binary.parent), self._previous["PATH"] or ""])
        except BaseException:
            self._put_back()
            raise

    def _put_back(self) -> None:
        if self._temp is not None:  # page images of scans never stay behind
            shutil.rmtree(self._temp, ignore_errors=True)
        tempfile.tempdir = self._previous_tempdir
        for name, value in self._previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


_ENVIRONMENT = _Environment()
_PREPARING = threading.Lock()  # two calls never copy the same missing files at once


def _run(src: Path, dst: Path, tessdata: TessData, output_type: str, jobs: int | None):
    with _ENVIRONMENT.use(tessdata.folder):
        return ocrmypdf.ocr(
            src,
            dst,
            language=tessdata.language,
            output_type=output_type,
            pdfa_backend="internal",  # never Ghostscript
            rasterizer="pypdfium",  # never Ghostscript
            optimize=0,  # the optimizer would ask Ghostscript for its version; scans stay as is
            # Scanners' own hidden text (often wrong on Turkish letters) is read again in
            # Turkish; visible text in born-digital pages is kept.
            mode="redo",
            jobs=jobs or default_workers(),
            plugins=[layer_plugin.__name__],
            # Threads by default; EVRAKCI_OCR_SURECLER=1 uses worker processes instead (the
            # Windows smoke test checks that the frozen app can start them).
            use_threads=os.environ.get("EVRAKCI_OCR_SURECLER") != "1",
            progress_bar=False,
        )


def add_text_layer(
    src: Path,
    dst: Path,
    tessdata: TessData | None = None,
    pdfa: bool = True,
    jobs: int | None = None,
    blank: Blank | None = None,
) -> TextLayerResult:
    """Add the text layer to `src`, written to `dst`.

    `blank` keeps areas out of the text layer (section 4.2 of the label-reading design): the
    page is OCR'd again from a copy with those areas painted white, and that text layer
    replaces the page's own. The page image is never changed. A page that cannot be blanked
    safely gets no text layer at all (listed in `withheld`); when even that cannot be made
    sure, nothing is written to `dst` and EngineUnavailable is raised.
    """
    src, dst = Path(src), Path(dst)
    if find_tesseract() is None:
        raise EngineUnavailable("Tesseract bulunamadı")
    tessdata = tessdata or default_tessdata()
    dst.parent.mkdir(parents=True, exist_ok=True)
    if not blank:
        return _add_layer(src, dst, tessdata, pdfa, jobs)
    # The full text layer is only ever written to a private folder: `dst` gets the file
    # after the sensitive areas are out, so no error or interruption can leave them in it.
    work = Path(tempfile.mkdtemp(prefix="evrakci-hassas-"))
    try:
        full = work / "tam.pdf"
        result = _add_layer(src, full, tessdata, pdfa, jobs)
        try:
            withheld = _keep_out(src, full, work, tessdata, jobs, blank)
        except EngineUnavailable:
            raise
        except Exception as error:  # noqa: BLE001 - nothing reaches `dst`
            raise EngineUnavailable(
                f"Hassas alan metin katmanından çıkarılamadı: {src.name} ({error})") from error
        shutil.move(full, dst)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return TextLayerResult(dst, result.pdfa, result.note, withheld)


def _add_layer(src: Path, dst: Path, tessdata: TessData, pdfa: bool,
               jobs: int | None) -> TextLayerResult:
    try:
        if tessdata.folder is not None:
            with _PREPARING:
                prepare_tessdata(tessdata.folder)
        reason = ""
        try:
            code = _run(src, dst, tessdata, "pdfa-2" if pdfa else "pdf", jobs)
        except exceptions.PdfaConversionFailedError as error:
            code = ocrmypdf.ExitCode.pdfa_conversion_failed
            reason = " ".join(str(error).split())[:200]
        if pdfa and code == ocrmypdf.ExitCode.pdfa_conversion_failed:
            dst.unlink(missing_ok=True)
            code = _run(src, dst, tessdata, "pdf", jobs)
            if code != ocrmypdf.ExitCode.ok:
                raise EngineUnavailable(f"Metin katmanı eklenemedi: {src.name} (kod {code})")
            note = f"{PDFA_FALLBACK_NOTE} ({reason})" if reason else PDFA_FALLBACK_NOTE
            return TextLayerResult(dst, pdfa=False, note=note)
        if code != ocrmypdf.ExitCode.ok:
            raise EngineUnavailable(f"Metin katmanı eklenemedi: {src.name} (kod {code})")
    except exceptions.EncryptedPdfError as error:
        raise EngineUnavailable(f"PDF şifreli: {src.name}") from error
    except exceptions.MissingDependencyError as error:
        raise EngineUnavailable(f"Gerekli bir program eksik: {error}") from error
    except (exceptions.InputFileError, exceptions.BadArgsError) as error:
        raise EngineUnavailable(f"PDF okunamadı veya bozuk: {src.name}") from error
    except exceptions.ExitCodeException as error:
        detail = f" ({error})" if str(error).strip() else ""
        raise EngineUnavailable(f"Metin katmanı eklenemedi: {src.name}{detail}") from error
    except EngineUnavailable:
        raise
    except Exception as error:  # anything else inside OCRmyPDF/pikepdf: a clear Turkish message
        raise EngineUnavailable(f"Metin katmanı eklenemedi: {src.name} ({error})") from error
    return TextLayerResult(dst, pdfa=pdfa)


AREA_CHECK_PAD_PX = 6  # the final check of an area looks this much (300 dpi px) wider
BLANK_CHECK_DPI = 100  # the painted copy is rendered at this resolution to check the paint
OCR_FORM_PREFIX = "/OCR-"  # OCRmyPDF draws its text layer as a form XObject with this prefix


def _keep_out(src: Path, full: Path, work: Path, tessdata: TessData, jobs: int | None,
              blank: Blank) -> tuple[int, ...]:
    """Take the blanked areas out of `full`'s text layer, in place. Returns the pages that
    got no text layer although only some areas were meant to be left out."""
    with pikepdf.open(full) as pdf:
        count = len(pdf.pages)
    pages = sorted(index for index, boxes in blank.items()
                   if 0 <= index < count and (boxes is None or len(boxes)))
    boxed = [index for index in pages if blank[index] is not None]
    withhold = [index for index in pages if blank[index] is None]
    try:
        if boxed:
            painted, ocred = work / "boyali.pdf", work / "boyali_ocr.pdf"
            _paint_copy(src, painted, boxed, blank)
            code = _run(painted, ocred, tessdata, "pdf", jobs)
            if code != ocrmypdf.ExitCode.ok:
                raise EngineUnavailable(f"kod {code}")
            _graft(full, ocred, boxed, work / "asili.pdf")
        failed: list[int] = []
    except Exception:  # noqa: BLE001 - any failure: those pages get no text layer
        failed = boxed
    if withhold or failed:
        strip_text(full, [*withhold, *failed])
    # Last, the areas themselves are read back: any character left in one (born-digital
    # text, or a text layer drawn some other way) costs that page all its text.
    left = text_in_areas(full, {index: blank[index] for index in boxed if index not in failed})
    if left:
        strip_text(full, left)
    return tuple(sorted({*failed, *left}))


def _to_user(page: pikepdf.Page, box: Box, dpi: int = DPI) -> tuple[float, ...]:
    """A box in pixels of the displayed page (its /Rotate applied) in the page's own
    coordinates: x0, y0, width, height."""
    scale = 72 / dpi
    left, bottom, right, top = (float(v) for v in page.cropbox)
    rotate = int(page.obj.get("/Rotate", 0)) % 360
    points = []
    for u, v in ((box[0] * scale, box[1] * scale), (box[2] * scale, box[3] * scale)):
        if rotate == 90:
            points.append((left + v, bottom + u))
        elif rotate == 180:
            points.append((right - u, bottom + v))
        elif rotate == 270:
            points.append((right - v, top - u))
        else:
            points.append((left + u, top - v))
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)


def _paint_copy(src: Path, painted: Path, pages: list[int], blank: Blank) -> None:
    """A PDF of `pages` of `src`, with their blank areas painted white on top; checked by
    rendering it."""
    with pikepdf.open(src) as pdf, pikepdf.new() as out:
        for index in pages:
            out.pages.append(pdf.pages[index])
        for page, index in zip(out.pages, pages, strict=True):
            rects = b"".join(b"%.3f %.3f %.3f %.3f re\n" % _to_user(page, box)
                             for box in blank[index])
            page.contents_add(out.make_stream(b"q\n"), prepend=True)
            page.contents_add(out.make_stream(b"Q\nq 1 g\n" + rects + b"f\nQ\n"))
        out.save(painted)
    with PDFIUM_LOCK:
        document = pdfium.PdfDocument(str(painted))
        try:
            for number, index in enumerate(pages):
                page = document[number]
                try:
                    image = page.render(scale=BLANK_CHECK_DPI / 72,
                                        grayscale=True).to_pil().convert("L")
                finally:
                    page.close()
                for box in blank[index]:
                    x0, y0, x1, y1 = (round(v * BLANK_CHECK_DPI / DPI) for v in box)
                    inner = (x0 + 1, y0 + 1, x1 - 1, y1 - 1)
                    if inner[0] < inner[2] and inner[1] < inner[3]:
                        if image.crop(inner).getextrema()[0] < 250:
                            raise ValueError("hassas alan boyanamadı")
        finally:
            document.close()


def _ocr_forms(page: pikepdf.Page) -> list[tuple[pikepdf.Name, pikepdf.Object]]:
    resources = page.obj.get("/Resources")
    xobjects = resources.get("/XObject") if resources is not None else None
    if xobjects is None:
        return []
    return [(name, value) for name, value in xobjects.items()
            if str(name).startswith(OCR_FORM_PREFIX)]


def _page_texts(path: Path, pages: list[int]) -> list[str]:
    with PDFIUM_LOCK:
        document = pdfium.PdfDocument(str(path))
        try:
            texts = []
            for index in pages:
                page = document[index]
                try:
                    textpage = page.get_textpage()
                    texts.append(" ".join(textpage.get_text_range().split()))
                    textpage.close()
                finally:
                    page.close()
            return texts
        finally:
            document.close()


def _graft(full: Path, ocred: Path, pages: list[int], temp: Path) -> None:
    """Put the text layer of the painted copy (page n of `ocred` is page `pages[n]`) in place
    of `full`'s own; done only when every page then has exactly the painted copy's text."""
    with pikepdf.open(full) as pdf, pikepdf.open(ocred) as painted:
        for number, index in enumerate(pages):
            mine, theirs = _ocr_forms(pdf.pages[index]), _ocr_forms(painted.pages[number])
            if len(mine) != 1 or len(theirs) != 1:
                raise ValueError("metin katmanı beklenen biçimde değil")
            (name, form), (_, other) = mine[0], theirs[0]
            if any(abs(float(a) - float(b)) > 1 for a, b in zip(form.BBox, other.BBox,
                                                                  strict=True)):
                raise ValueError("metin katmanının boyutu farklı")
            pdf.pages[index].obj.Resources.XObject[name] = pdf.copy_foreign(other)
        pdf.save(temp)
    if _page_texts(temp, pages) != _page_texts(ocred, list(range(len(pages)))):
        raise ValueError("hassas alan metin katmanından çıkarılamadı")
    os.replace(temp, full)


def _without_text(operations) -> list:
    """Content stream operations without any text object (BT ... ET)."""
    kept, depth = [], 0
    for operands, operator in operations:
        name = str(operator)
        if name == "BT":
            depth += 1
        elif name == "ET" and depth:
            depth -= 1
        elif not depth:
            kept.append((operands, operator))
    return kept


def _strip_forms(pdf: pikepdf.Pdf, resources, seen: set) -> None:
    xobjects = resources.get("/XObject") if resources is not None else None
    for _, form in (xobjects.items() if xobjects is not None else ()):
        if not isinstance(form, pikepdf.Stream) or form.get("/Subtype") != "/Form":
            continue
        key = form.objgen
        if key != (0, 0) and key in seen:
            continue
        seen.add(key)
        form.write(pikepdf.unparse_content_stream(
            _without_text(pikepdf.parse_content_stream(form))))
        _strip_forms(pdf, form.get("/Resources"), seen)


def _strip_page(pdf: pikepdf.Pdf, page: pikepdf.Page) -> None:
    """Remove every text object from the page, its forms and its annotations; images stay."""
    page.obj.Contents = pdf.make_stream(pikepdf.unparse_content_stream(
        _without_text(pikepdf.parse_content_stream(page))))
    _strip_forms(pdf, page.obj.get("/Resources"), set())
    if "/Annots" in page.obj:
        del page.obj["/Annots"]


def strip_text(path: Path, pages: Sequence[int]) -> None:
    """Remove all text (scanner's hidden text, our text layer, born-digital text) from
    `pages` of `path`, in place. The file changes only when those pages are then without
    any text; otherwise EngineUnavailable is raised and the file is left as it was."""
    path = Path(path)
    pages = sorted(set(pages))
    if not pages:
        return
    temp = path.with_name(path.name + ".metinsiz")
    try:
        try:
            with pikepdf.open(path) as pdf:
                for index in pages:
                    _strip_page(pdf, pdf.pages[index])
                pdf.save(temp)
            left = any(_page_texts(temp, pages))
        except Exception as error:  # noqa: BLE001
            raise EngineUnavailable(
                f"Hassas alan metinden çıkarılamadı: {path.name} ({error})") from error
        if left:
            raise EngineUnavailable(f"Hassas alan metinden çıkarılamadı: {path.name}")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def text_in_areas(path: Path, areas: Blank) -> list[int]:
    """The pages (from 0) of `path` with any character whose centre lies in one of their
    areas (pixels of the displayed page at `render.DPI`, widened by AREA_CHECK_PAD_PX);
    an area of None is the whole page."""
    found = []
    with pikepdf.open(path) as pdf:
        boxes = {index: None if area is None else [
            _to_user(pdf.pages[index], (b[0] - AREA_CHECK_PAD_PX, b[1] - AREA_CHECK_PAD_PX,
                                        b[2] + AREA_CHECK_PAD_PX, b[3] + AREA_CHECK_PAD_PX))
            for b in area] for index, area in areas.items() if 0 <= index < len(pdf.pages)}
    with PDFIUM_LOCK:
        document = pdfium.PdfDocument(str(path))
        try:
            for index, rects in sorted(boxes.items()):
                page = document[index]
                try:
                    textpage = page.get_textpage()
                    try:
                        for number in range(textpage.count_chars()):
                            if not textpage.get_text_range(number, 1).strip():
                                continue
                            left, bottom, right, top = textpage.get_charbox(number)
                            cx, cy = (left + right) / 2, (bottom + top) / 2
                            if rects is None or any(x <= cx <= x + w and y <= cy <= y + h
                                                    for x, y, w, h in rects):
                                found.append(index)
                                break
                    finally:
                        textpage.close()
                finally:
                    page.close()
        finally:
            document.close()
    return found
