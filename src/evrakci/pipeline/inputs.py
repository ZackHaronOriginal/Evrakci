"""Scan input from a folder: which PDFs, in what order."""

from __future__ import annotations

import re
import sys
from pathlib import Path

__all__ = ["ORDERS", "sorted_pdfs"]

ORDERS = ("olusturma", "degistirme", "ad")


def _natural_key(name: str) -> list:
    """`tarama_2` before `tarama_10`: digit runs compare as numbers, the rest casefolded."""
    return [int(part) if part.isdigit() else part
            for part in re.split(r"(\d+)", name.casefold())]


def sorted_pdfs(folder: Path, order: str = "olusturma", recursive: bool = False) -> list[Path]:
    """The `*.pdf` files directly in `folder` (any letter case), in `order`: by creation time
    (modification time where the system keeps none), by modification time, or by name. Equal
    times fall back to the natural name order. `recursive` also takes the subfolders' files (the
    tie-break is then the natural order of the path relative to `folder`)."""
    if order not in ORDERS:
        raise ValueError(f"unknown order: {order}")
    root = Path(folder)
    found = root.rglob("*") if recursive else root.iterdir()
    files = [p for p in found if p.suffix.casefold() == ".pdf" and p.is_file()]
    files.sort(key=lambda p: _natural_key(p.relative_to(root).as_posix()))
    if order == "ad":
        return files

    def when(path: Path) -> float:
        stat = path.stat()
        if order == "olusturma":
            if hasattr(stat, "st_birthtime"):
                return stat.st_birthtime
            if sys.platform == "win32":  # no st_birthtime on Windows: ctime is the creation time
                return stat.st_ctime
        return stat.st_mtime

    return sorted(files, key=when)  # stable: equal times keep the natural name order
