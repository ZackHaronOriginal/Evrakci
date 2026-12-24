"""The quick ways to compare names and keys give exactly what comparing them all gives."""

import random
import time

from evrakci.pipeline.firms import PageKeys, RoleValue, link_firms
from evrakci.pipeline.mentions import find_names
from evrakci.pipeline.ocr.metrics import edit_ops
from evrakci.pipeline.templates.keys import (
    NearKeys,
    bounded_distance,
    distance,
    start_distance,
)


def texts(rnd: random.Random, letters: str, longest: int, count: int) -> list[str]:
    return ["".join(rnd.choices(letters, k=rnd.randint(0, longest))) for _ in range(count)]


def edits(a: str, b: str) -> int:
    return sum(kind != "eq" for kind, *_ in edit_ops(a, b))


def test_distance_is_the_plain_edit_distance():
    rnd = random.Random(1)
    for letters, longest in (("AB", 8), ("ABCÇ1", 30), ("ABCDEFGHIİ0123", 90)):
        for a, b in zip(texts(rnd, letters, longest, 150), texts(rnd, letters, longest, 150),
                        strict=True):
            plain = edits(a, b)
            assert distance(a, b) == distance(b, a) == plain
            for limit in (0, 1, 3, 5):
                assert bounded_distance(a, b, limit) == min(plain, limit + 1)


def test_start_distance_is_the_best_start():
    rnd = random.Random(2)
    for text, name in zip(texts(rnd, "ABC", 14, 200), texts(rnd, "ABC", 10, 200), strict=True):
        if name:
            assert start_distance(text, name) == min(
                edits(text[:end], name) for end in range(len(text) + 1))


def test_near_keys_finds_what_a_full_look_finds_in_the_same_order():
    rnd = random.Random(3)
    for letters in ("AB", "0123456789"):
        for _ in range(60):
            keys, known = NearKeys(), []
            for key in dict.fromkeys(texts(rnd, letters, 9, 30)):
                keys.add(key)  # asked between two additions, as the linking does
                known.append(key)
                asked, limit = texts(rnd, letters, 9, 1)[0], rnd.randint(0, 5)
                assert list(keys.near(asked, limit)) == [
                    k for k in known if edits(k, asked) <= limit]


def test_thousands_of_firms_are_linked_in_seconds():
    """Each name was once compared with every other: 4,000 pages took minutes."""
    rnd = random.Random(4)
    names = ["".join(rnd.choices("ABCDEFGHIKLMNOPRSTUVYZ", k=50)) for _ in range(2000)]
    pages = [PageKeys(f"p{n}", (RoleValue("sicil", False, f"{n // 2:07d}", 0.95, False),
                               RoleValue("unvan", True, names[n // 2], 0.95, False)))
             for n in range(4000)]
    start = time.process_time()
    links = link_firms(pages, 0, (), 0.6)
    found = find_names({f"p{n}": "X" * 900 + name for n, name in enumerate(names)},
                       {name: name for name in names})
    assert time.process_time() - start < 20  # about 1 s; comparing them all takes minutes
    assert len(set(links.firms.values())) == 2000
    assert found == {f"p{n}": (name,) for n, name in enumerate(names)}
