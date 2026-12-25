"""What two readings are compared by. Kept apart from runs.py so label finding can use it
without importing the grouping code (runs imports templates)."""

from __future__ import annotations

import unicodedata
from collections import deque
from collections.abc import Iterator, Sequence
from functools import lru_cache

from evrakci.pipeline.templates.model import turkish_upper

KEPT_KEY = 100  # a longer text (a whole page) is not asked for again


def compare_key(text: str, equivalents: Sequence[tuple[str, str]]) -> str:
    """What two readings are compared by: NFC, Turkish upper case, equivalents applied
    (longest find first), then only letters and digits."""
    make = _kept_key if len(text) <= KEPT_KEY else _make_key
    return make(text, tuple(map(tuple, equivalents)))


def _make_key(text: str, equivalents: tuple[tuple[str, str], ...]) -> str:
    upper = turkish_upper(unicodedata.normalize("NFC", text))
    for find, replace in sorted(equivalents, key=lambda pair: -len(pair[0])):
        upper = upper.replace(turkish_upper(find), turkish_upper(replace))
    return "".join(filter(str.isalnum, upper))


# The words of a page are asked for again for every label, a value in every grouping round.
_kept_key = lru_cache(maxsize=1 << 15)(_make_key)


@lru_cache(maxsize=4096)
def _places(text: str) -> dict[str, int]:
    """Where each character stands in `text`, as the bits of a number (bit 0: the first)."""
    places: dict[str, int] = {}
    for i, char in enumerate(text):
        places[char] = places.get(char, 0) | (1 << i)
    return places


def _last_row(a: str, b: str) -> Iterator[int]:
    """The edit distance of `a` (not empty) to the first 1, 2, … characters of `b`: the last
    row of the usual table, a whole column of it at a time as the bits of a number (Myers 1999,
    in Hyyrö's form)."""
    places = _places(a)
    ones = (1 << len(a)) - 1
    last = 1 << (len(a) - 1)
    up, down, score = ones, 0, len(a)  # the column's steps of +1 and of -1
    for char in b:
        match = places.get(char, 0)
        level = (((match & up) + up) ^ up) | match | down
        right_up = down | (ones & ~(level | up))
        right_down = up & level
        if right_up & last:
            score += 1
        elif right_down & last:
            score -= 1
        right_up = (right_up << 1) | 1  # the table's first row grows by one a column
        up = ((right_down << 1) | ~(level | right_up)) & ones
        down = right_up & level & ones
        yield score


@lru_cache(maxsize=1 << 16)  # the grouping asks for the same pairs again every round
def distance(a: str, b: str) -> int:
    """The edits (a letter changed, left out or added) between two texts."""
    if a == b:
        return 0
    if len(a) < len(b):
        a, b = b, a
    return deque(_last_row(a, b), maxlen=1).pop() if b else len(a)


def bounded_distance(a: str, b: str, limit: int) -> int:
    """`distance(a, b)` when it is at most `limit`, else `limit + 1`."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    return min(distance(a, b), limit + 1)


def start_distance(text: str, name: str) -> int:
    """The edits between `name` (not empty) and the start of `text` that is nearest to it."""
    return min(_last_row(name, text), default=len(name)) if text else len(name)


def _cuts(length: int, parts: int) -> list[tuple[int, int]]:
    return [(length * i // parts, length * (i + 1) // parts) for i in range(parts)]


class NearKeys:
    """Comparison keys in the order they came, asked which of them are at most a few edits from
    another one. A key in `limit` + 1 parts keeps one of them whole through `limit` edits, moved
    by at most `limit` places: only the keys that share such a part are compared, so a pile
    with thousands of names does not compare each with all the others."""

    def __init__(self) -> None:
        self._keys: list[str] = []
        # limit -> how many of the keys are in the table, and the table:
        # (key length, part number, the part) -> the keys that have it, by number
        self._tables: dict[int, tuple[int, dict[tuple[int, int, str], list[int]]]] = {}

    def add(self, key: str) -> None:
        self._keys.append(key)

    def _table(self, limit: int) -> dict[tuple[int, int, str], list[int]]:
        done, table = self._tables.get(limit, (0, {}))
        for number in range(done, len(self._keys)):
            key = self._keys[number]
            for part, (start, end) in enumerate(_cuts(len(key), limit + 1)):
                table.setdefault((len(key), part, key[start:end]), []).append(number)
        self._tables[limit] = (len(self._keys), table)
        return table

    def near(self, key: str, limit: int) -> Iterator[str]:
        """The keys at most `limit` edits from `key`, in the order they came. (A key shorter
        than its number of parts has empty ones, which every key shares: it is compared.)"""
        table = self._table(limit)
        numbers: set[int] = set()
        for length in range(max(0, len(key) - limit), len(key) + limit + 1):
            for part, (start, end) in enumerate(_cuts(length, limit + 1)):
                for at in range(max(0, start - limit), start + limit + 1):
                    if at + end - start <= len(key):
                        numbers.update(table.get((length, part, key[at:at + end - start]), ()))
        for number in sorted(numbers):
            if bounded_distance(self._keys[number], key, limit) <= limit:
                yield self._keys[number]
