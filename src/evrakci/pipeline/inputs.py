"""Scan input from a folder: which PDFs, in what order."""

from __future__ import annotations

import re
from pathlib import Path

__all__ = ["ORDERS", "sorted_pdfs"]

ORDERS = ("olusturma", "degistirme", "ad")


def _natural_key(name: str) -> list:
    """`tarama_2` before `tarama_10`: digit runs compare as numbers, the rest casefolded."""
    return [int(part) if part.isdigit() else part
            for part in re.split(r"(\d+)", name.casefold())]


def sorted_pdfs(folder: Path, order: str = "olusturma") -> list[Path]:
    """The `*.pdf` files directly in `folder` (any letter case), in `order`: by creation time
    (modification time where the system keeps none), by modification time, or by name. Equal
    times fall back to the natural name order."""
    if order not in ORDERS:
        raise ValueError(f"unknown order: {order}")
    files = [p for p in Path(folder).iterdir() if p.suffix.casefold() == ".pdf" and p.is_file()]
    files.sort(key=lambda p: _natural_key(p.name))
    if order == "ad":
        return files

    def when(path: Path) -> float:
        stat = path.stat()
        if order == "olusturma":
            return getattr(stat, "st_birthtime", stat.st_mtime)
        return stat.st_mtime

    return sorted(files, key=when)  # stable: equal times keep the natural name order
