"""Scan input from a folder: which PDFs, in what order."""

from __future__ import annotations

import re
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

__all__ = ["ORDERS", "TIES", "pdf_creation_date", "sorted_pdfs"]

# olusturma: file creation time; degistirme: modification time; ad: natural file name;
# pdf: the creation date written inside the PDF (scanners set it); boyut: file size
ORDERS = ("olusturma", "degistirme", "ad", "pdf", "boyut")
TIES = ("ad", "olusturma", "degistirme", "boyut")  # what decides between equal order values

_PDF_DATE = re.compile(r"D?:?(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?(\d{2})?"
                       r"(?:([Zz+-])(\d{2})?'?(\d{2})?'?)?")


def _natural_key(name: str) -> list:
    """`tarama_2` before `tarama_10`: digit runs compare as numbers, the rest casefolded."""
    return [int(part) if part.isdigit() else part
            for part in re.split(r"(\d+)", name.casefold())]


def pdf_creation_date(path: Path) -> float | None:
    """The CreationDate in the PDF's own information (`D:YYYYMMDDHHmmSS+HH'mm'`), as a POSIX
    time (a date with no zone is taken as UTC); None when it has none or cannot be read."""
    try:
        import pypdfium2 as pdfium

        from evrakci.pipeline.pdfium_lock import PDFIUM_LOCK

        with PDFIUM_LOCK:
            pdf = pdfium.PdfDocument(str(path))
            try:
                text = pdf.get_metadata_dict().get("CreationDate", "")
            finally:
                pdf.close()
    except Exception:  # noqa: BLE001 - an unreadable file only has no date to sort by
        return None
    match = _PDF_DATE.match(text.strip()) if text else None
    if match is None:
        return None
    year, month, day, hour, minute, second, sign, zh, zm = match.groups()
    try:
        moment = datetime(int(year), int(month or 1), int(day or 1), int(hour or 0),
                          int(minute or 0), int(second or 0), tzinfo=UTC)
    except ValueError:
        return None
    try:
        if sign in ("+", "-"):
            offset = timedelta(hours=int(zh or 0), minutes=int(zm or 0))
            moment -= offset if sign == "+" else -offset
        return moment.timestamp()
    except (OverflowError, ValueError, OSError):  # a date at the calendar's edge
        return None


def _file_value(path: Path, kind: str) -> float:
    stat = path.stat()
    if kind == "boyut":
        return stat.st_size
    if kind == "olusturma":
        if hasattr(stat, "st_birthtime"):
            return stat.st_birthtime
        if sys.platform == "win32":  # no st_birthtime on Windows: ctime is the creation time
            return stat.st_ctime
    return stat.st_mtime


def sorted_pdfs(folder: Path, order: str = "olusturma", recursive: bool = False,
                tie: str = "ad") -> list[Path]:
    """The `*.pdf` files directly in `folder` (any letter case), in `order`: by creation time
    (modification time where the system keeps none), by modification time, by name, by the
    date inside the PDF (files without one come last) or by size. Equal values fall back to
    `tie` (natural name order by default; a time or size tie falls back to the name in turn).
    `recursive` also takes the subfolders' files (names are then the path relative to
    `folder`)."""
    if order not in ORDERS:
        raise ValueError(f"unknown order: {order}")
    if tie not in TIES:
        raise ValueError(f"unknown tie-break: {tie}")
    root = Path(folder)
    found = root.rglob("*") if recursive else root.iterdir()
    files = [p for p in found if p.suffix.casefold() == ".pdf" and p.is_file()]
    files.sort(key=lambda p: _natural_key(p.relative_to(root).as_posix()))
    if order == "ad":
        return files
    if tie != "ad":  # stable sorts: the least significant key first
        files.sort(key=lambda p: _file_value(p, tie))
    if order == "pdf":
        dates = {p: pdf_creation_date(p) for p in files}
        return sorted(files, key=lambda p: (dates[p] is None, dates[p] or 0.0))
    return sorted(files, key=lambda p: _file_value(p, order))
