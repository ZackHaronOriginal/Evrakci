"""Run an export: write the named PDFs, add the text layer, write index.xlsx.

The command line and the window both call `export_job`, so they always do the same thing.
"""

from __future__ import annotations

import math
import os
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import pikepdf

from evrakci.pipeline.cuts import document_template, template_by_page
from evrakci.pipeline.disk_errors import NO_ROOM, disk_message, disk_reason, technical
from evrakci.pipeline.export import (
    CHECK_NO_LAYER,
    CHECK_SENSITIVE_FAILED,
    CHECK_SENSITIVE_MISSING,
    CHECK_SUBFOLDER,
    NOTE_SHORTENED,
    ExportItem,
    clash_note,
    pages_check,
    plan_export,
)
from evrakci.pipeline.index import write_index
from evrakci.pipeline.job import Job, LastExport, job_state
from evrakci.pipeline.naming import fit_names, unique_names
from evrakci.pipeline.ocr.engine import EngineUnavailable
from evrakci.pipeline.ocr.textlayer import (
    TextLayerResult,
    add_text_layer,
    strip_text,
    text_in_areas,
)
from evrakci.pipeline.readers import Places, default_workers, in_order
from evrakci.pipeline.render import PageRenderer
from evrakci.pipeline.templates.label_lists import lists_of
from evrakci.pipeline.templates.model import Template
from evrakci.pipeline.templates.read import sensitive_pages, sensitive_regions
from evrakci.pipeline.writer import write_documents

Progress = Callable[[str, int, int], None]  # stage ("write" | "layer"), done, total


class ExportError(Exception):
    """The export stopped; the message (Turkish) says what was written and what was not."""


@dataclass
class ExportResult:
    items: list[ExportItem]
    paths: list[Path]
    # Per file with a text layer: (is PDF/A, note when it is not)
    notes: dict[Path, tuple[bool, str | None]] = field(default_factory=dict)
    index_written: bool = False
    with_layer: bool = False  # every file got the searchable text layer

    @property
    def needing_check(self) -> int:
        return sum(1 for item in self.items if item.checks)


def plan_names(job: Job, templates: Mapping[str, Template | None], out_dir: Path,
               check_subfolder: bool = True) -> list[ExportItem]:
    """The documents with the names that will be written into `out_dir` (cut to fit the folder
    path, made unique per folder) and `name_note` saying why a name differs from the pattern.
    With `check_subfolder`, documents that need a check get `folder` = "Kontrol gerekenler".
    The window's list, the CLI and `export_job` all use this, so the preview equals the files
    written. Raises ValueError (Turkish message) when the folder path is too long for any name."""
    items = plan_export(job, templates)
    out_dir = Path(out_dir)
    original = [i.name for i in items]
    separate = {n for n, i in enumerate(items) if i.checks} if check_subfolder else set()
    while True:  # a name cut by the path limit gets a check, which moves it one folder deeper
        fitted = _fit(original, separate, out_dir)
        moved = {n for n, (a, b) in enumerate(zip(original, fitted, strict=True))
                 if a != b and n not in separate} if check_subfolder else set()
        if not moved:
            break
        separate |= moved
    for n, (item, name) in enumerate(zip(items, fitted, strict=True)):
        if n in separate:
            item.folder = CHECK_SUBFOLDER
        if name == item.name:
            continue
        if len(name) < item.keep:  # a required value would be cut: never silently
            item.checks.append("zorunlu değer dosya adına sığmadı (klasör yolu uzun)")
            name = f"belge_{item.number:03d}"
            item.name_note = ""  # the fallback name has nothing left of an earlier note
        else:
            item.checks.append(NOTE_SHORTENED.lower())
            item.name_note = NOTE_SHORTENED
        item.name = name
    for folder in dict.fromkeys(i.folder for i in items):  # clashes are per folder
        group = [i for i in items if i.folder == folder]
        for item, name in zip(group, unique_names([i.name for i in group]), strict=True):
            if name != item.name:
                item.name_note = clash_note(name[len(item.name):])
            item.name = name
    return items


def _fit(names: list[str], separate: set[int], out_dir: Path) -> list[str]:
    """Names cut to fit their own folder: the export folder, or its check subfolder."""
    main = fit_names(names, out_dir)
    if not separate:
        return main
    deep = fit_names(names, out_dir / CHECK_SUBFOLDER)
    return [deep[n] if n in separate else main[n] for n in range(len(names))]


def export_job(
    job: Job,
    batch_files: Mapping[str, Path],
    templates: Mapping[str, Template | None],
    out_dir: Path,
    with_layer: bool = True,
    progress: Progress | None = None,
    engine=None,
    add_layer=add_text_layer,
    tessdata=None,
    check_subfolder: bool = True,
) -> ExportResult:
    """Raises EngineUnavailable before writing anything if the text layer cannot be made."""
    out_dir = Path(out_dir)
    if out_dir.exists() and not out_dir.is_dir():
        raise ExportError(f"Hedef bir klasör değil, bir dosya: {out_dir}. Bir klasör seçin.")
    try:
        items = plan_names(job, templates, out_dir, check_subfolder)
    except ValueError as error:
        raise ExportError(str(error)) from None
    if with_layer and items:
        if engine is None:
            from evrakci.pipeline.ocr.tesseract import default_engine

            engine = default_engine()
        reason = engine.available()
        if reason:
            raise EngineUnavailable(reason)
    exported_at = datetime.now()  # one time for both places that write index.xlsx
    report = progress or (lambda stage, done, total: None)
    report("write", 0, len(items))
    def written_so_far() -> str:
        names = sorted(p.name for p in out_dir.glob("**/*.pdf")) if out_dir.is_dir() else []
        return ", ".join(names) or "yok"

    sensitive = [_sensitive_pages(job, item, templates) for item in items]
    clean: set[int] = set()  # documents whose sensitive pages are confirmed without text

    def clear(number: int, path: Path) -> None:
        # Text the scans already carry (a scanner's hidden text) never stays on a page with a
        # sensitive section: each file is cleared as soon as it is written.
        own, foreign = sensitive[number]
        try:
            strip_text(path, own | foreign)
        except Exception:  # noqa: BLE001 - the file may still hold the sensitive text
            _drop_unsafe(path, items[number])
            raise ExportError(
                f"{path.name}: hassas alan metinden çıkarılamadı; dosya silindi; yazılanlar: "
                f"{written_so_far()}; index.xlsx yazılmadı.") from None
        clean.add(number)

    created: list[Path] = []  # files this run created, in document order
    try:
        try:
            paths = write_documents(
                [i.document for i in items], batch_files, job.rotations, out_dir,
                names=[i.relative[:-4] for i in items],
                progress=lambda done, total: report("write", done, total),
                after_write=clear, created=created,
            )
        except FileExistsError:
            raise  # refused before creating that file: nothing of this run is at stake there
        except BaseException:
            # Stopped, interrupted or failed: a file this run created and has not cleared
            # never stays. Only files the writer reports as created are touched.
            for number, path in enumerate(created):
                if number not in clean and any(sensitive[number]):
                    path.unlink(missing_ok=True)
            raise
    except FileExistsError as error:
        earlier = (f" Önceki bir dışa aktarımdan kalmış olabilir: {out_dir}."
                   if error.errno is None else "")
        raise ExportError(f"{disk_message(error, out_dir)}{earlier} Boş bir klasör seçin.") \
            from None
    except OSError as error:
        reason = disk_reason(error, out_dir)
        advice = ("Yer açıp boş bir klasöre yeniden dışa aktarın." if reason == NO_ROOM
                  else "Sorunu giderip boş bir klasöre yeniden dışa aktarın.")
        raise ExportError(
            f"Dosyalar yazılamadı: {disk_message(error, out_dir)} "
            f"Yazılanlar: {written_so_far()}. "
            f"index.xlsx yazılmadı. {advice}"
        ) from None
    except (pikepdf.PdfError, KeyError, IndexError) as error:
        raise ExportError(
            f"Taranan dosya okunamadı: {_scan_name(error, batch_files)}. ({technical(error)}) "
            f"Yazılanlar: {written_so_far()}. "
            "index.xlsx yazılmadı; işin partilerini kontrol edin."
        ) from None
    result = ExportResult(items, paths, with_layer=with_layer and bool(paths))
    if with_layer and paths:
        workers = default_workers()
        # Twice as many pages as are worked on at once: while one document is put together,
        # the pages of the next are read (the text layer keeps its own limit on the pages).
        places, stopping = Places(2 * workers), threading.Event()
        # The original stays in place until the layered copy is complete.
        copies = [path.with_name(path.name + ".gecici") for path in paths]

        def layer_copy(number: int) -> tuple[TextLayerResult | Exception, dict]:
            path, item = paths[number], items[number]
            blank = {}
            try:
                with places.take(len(item.document.page_ids), stopping.is_set) as jobs:
                    blank = _sensitive_areas(job, item, templates, path, engine,
                                             *sensitive[number])
                    options = {"blank": blank} if blank else {}
                    return add_layer(path, copies[number], tessdata=tessdata, jobs=jobs,
                                     **options), blank
            except (EngineUnavailable, OSError) as error:
                return error, blank  # told in its turn, after the documents before it

        layers = in_order(range(len(paths)), layer_copy, workers)
        try:
            for number, (path, item) in enumerate(zip(paths, items, strict=True), start=1):
                report("layer", number - 1, len(paths))
                layer, blank = next(layers)
                missing = sorted(index for index, boxes in blank.items() if boxes is None)
                if missing:
                    item.checks.append(pages_check(CHECK_SENSITIVE_MISSING, missing))
                try:
                    if isinstance(layer, Exception):
                        raise layer
                    os.replace(copies[number - 1], path)
                except (EngineUnavailable, OSError) as error:
                    why = (disk_message(error, out_dir) if isinstance(error, OSError)
                           else str(error))
                    done = ", ".join(p.name for p in paths[: number - 1]) or "yok"
                    for later in items[number - 1:]:
                        later.checks.append(CHECK_NO_LAYER)
                    index_note = _write_index_quietly(items, job, out_dir, exported_at, result)
                    raise ExportError(
                        f"{path.name}: {why.rstrip('.')}. Tüm belgeler yazıldı; "
                        f"metin katmanı eklenenler: {done}."
                        f" {index_note}"
                    ) from None
                try:  # the areas read back from the final file must hold no character
                    left = text_in_areas(path, blank) if blank else []
                    if left:
                        strip_text(path, left)
                except Exception:  # noqa: BLE001 - the file may hold the sensitive text
                    _drop_unsafe(path, item)
                    for later in items[number:]:
                        later.checks.append(CHECK_NO_LAYER)
                    index_note = _write_index_quietly(items, job, out_dir, exported_at, result)
                    raise ExportError(
                        f"{path.name}: hassas alan metinden çıkarılamadı; dosya silindi; "
                        f"{index_note}") from None
                withheld = {*layer.withheld, *left}
                if withheld:
                    item.checks.append(pages_check(CHECK_NO_LAYER, withheld))
                item.pdfa = layer.pdfa
                if not layer.pdfa and layer.note:
                    item.pdfa_note = layer.note
                result.notes[path] = (layer.pdfa, layer.note)
        finally:
            stopping.set()  # documents still waiting for a place are not begun
            layers.close()
            for copy in copies:
                copy.unlink(missing_ok=True)
        report("layer", len(paths), len(paths))
    if paths:
        try:
            write_index(items, job, out_dir / "index.xlsx", exported_at)
        except Exception as error:  # the PDFs are safe; say clearly what is missing
            raise ExportError(f"PDF'ler yazıldı ama index.xlsx yazılamadı: "
                              f"{_index_reason(error, out_dir)}") from None
        result.index_written = True
        _record_export(job, out_dir, exported_at, result)
    return result


def _drop_unsafe(path: Path, item: ExportItem) -> None:
    """A file that may still hold sensitive text is never left behind."""
    path.unlink(missing_ok=True)
    item.checks.append(CHECK_SENSITIVE_FAILED)


def _has_sensitive(template: Template | None) -> bool:
    return template is not None and any(
        s.sensitive for v in template.variables for s in v.sections)


def _sensitive_pages(job: Job, item: ExportItem,
                     templates: Mapping[str, Template | None]) -> tuple[set[int], set[int]]:
    """The document's pages (from 0) with a sensitive section of the document's template,
    and the pages whose own, different template has a sensitive section (mixed templates):
    those sections cannot be placed in this document, so those pages are withheld."""
    template_id, _ = document_template(job, item.document)
    count = len(item.document.page_ids)
    template = templates.get(template_id) if template_id is not None else None
    own = sensitive_pages(template, count) if _has_sensitive(template) else set()
    template_of = template_by_page(job)
    foreign = {index for index, pid in enumerate(item.document.page_ids)
               if template_of.get(pid) not in (None, template_id)
               and _has_sensitive(templates.get(template_of[pid]))}
    return own, foreign


def _sensitive_areas(job: Job, item: ExportItem, templates: Mapping[str, Template | None],
                     path: Path, engine, own: set[int],
                     foreign: set[int]) -> dict[int, list | None]:
    """The areas of the document's "Hassas alan" sections to keep out of its text layer, per
    page of the written file; None for a page whose area is unknown."""
    areas: dict[int, list | None] = {}
    if own:
        template_id, _ = document_template(job, item.document)
        template = templates[template_id]
        count, lists = len(item.document.page_ids), lists_of(templates)
        try:
            with PageRenderer(path) as pages:
                areas = sensitive_regions(template, count, pages.render, engine, lists)
                areas = {index: _on_stated_size(boxes, pages.paper_scale(index))
                         for index, boxes in areas.items()}
        except Exception:  # noqa: BLE001 - the file cannot be rendered: no area is known
            areas = {}
        areas = {index: areas.get(index) for index in own}  # anything missing is unknown
    areas.update(dict.fromkeys(foreign))
    return areas


def _on_stated_size(boxes: list | None, paper: float) -> list | None:
    """Boxes in pixels of the page at its paper size, in pixels of the size the file states
    (where the text layer is written), rounded outwards so that nothing is left uncovered."""
    if boxes is None or paper == 1.0:
        return boxes
    return [(math.floor(x0 / paper), math.floor(y0 / paper),
             math.ceil(x1 / paper), math.ceil(y1 / paper)) for x0, y0, x1, y1 in boxes]


def _index_reason(error: Exception, out_dir: Path) -> str:
    """Why index.xlsx was not written, in Turkish (the disk's own text is English)."""
    if isinstance(error, OSError):
        return disk_message(error, out_dir)
    return f"dosya hazırlanamadı ({technical(error)})."


def _scan_name(error: BaseException, batch_files: Mapping[str, Path]) -> str:
    """The scan file a read error is about: found in the error's text or key, else the first
    scan file of the job that is missing or unreadable."""
    text = str(error)
    for key, path in batch_files.items():
        if str(path) in text or path.name in text or (error.args and error.args[0] == key):
            return path.name
    for path in batch_files.values():
        try:
            with pikepdf.open(path):
                pass
        except Exception:  # noqa: BLE001 - any failure to open names this file
            return path.name
    return "bilinmiyor"


def _record_export(job: Job, out_dir: Path, exported_at: datetime, result: ExportResult) -> None:
    job.last_export = LastExport(
        exported_at.isoformat(timespec="minutes"), str(out_dir), len(result.items),
        result.needing_check, job_state(job))


def _write_index_quietly(items, job: Job, out_dir: Path, exported_at: datetime,
                         result: ExportResult) -> str:
    try:
        write_index(items, job, out_dir / "index.xlsx", exported_at)
    except Exception as error:
        return f"index.xlsx da yazılamadı: {_index_reason(error, out_dir)}"
    _record_export(job, out_dir, exported_at, result)  # files and index are on disk
    return "index.xlsx yazıldı; metin katmanı eksik olanlar orada işaretli."


def may_delete_after_export(result: ExportResult) -> bool:
    """'Delete after export' only after a full export: files, text layer and index written,
    nothing to check. Without the text layer the job is kept, so it can be exported again."""
    return (bool(result.paths) and result.index_written and result.with_layer
            and not result.needing_check)
