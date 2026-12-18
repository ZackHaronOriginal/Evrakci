"""What two readings are compared by. Kept apart from runs.py so label finding can use it
without importing the grouping code (runs imports templates)."""

from __future__ import annotations

import unicodedata
from collections.abc import Sequence

from evrakci.pipeline.ocr.metrics import edit_ops
from evrakci.pipeline.templates.model import turkish_upper


def compare_key(text: str, equivalents: Sequence[tuple[str, str]]) -> str:
    """What two readings are compared by: NFC, Turkish upper case, equivalents applied
    (longest find first), then only letters and digits."""
    upper = turkish_upper(unicodedata.normalize("NFC", text))
    for find, replace in sorted(equivalents, key=lambda pair: -len(pair[0])):
        upper = upper.replace(turkish_upper(find), turkish_upper(replace))
    return "".join(c for c in upper if c.isalnum())


def distance(a: str, b: str) -> int:
    return sum(1 for kind, _, _ in edit_ops(a, b) if kind != "eq")


def bounded_distance(a: str, b: str, limit: int) -> int:
    """`distance(a, b)` when it is at most `limit`, else `limit + 1`; stops as soon as every
    way through is over the limit (label search compares a great many phrases)."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1,
                               previous[j - 1] + (ca != cb)))
        if min(current) > limit:
            return limit + 1
        previous = current
    return previous[-1] if previous[-1] <= limit else limit + 1
