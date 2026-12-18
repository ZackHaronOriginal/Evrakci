"""Fast split: cuts found by galloping + binary search over generated batches."""

import math
import random

import pytest

from evrakci.pipeline.fastsplit import SplitOptions, split_runs


def pages(*runs):
    """[("A", 3), ("B", 1)] -> ["A", "A", "A", "B"]; a key of None is a key-less page."""
    return [key for key, length in runs for _ in range(length)]


def run(keys, hints=None, **options):
    reads = []

    def key_at(i):
        reads.append(i)
        return keys[i]

    result = split_runs(len(keys), key_at, options=SplitOptions(fast=True, **options),
                        hints=hints)
    assert len(reads) == len(set(reads)) == len(result.read)  # each page read at most once
    return result


def true_cuts(keys):
    keyed = [(i, k) for i, k in enumerate(keys) if k is not None]
    return [i for (_, a), (i, b) in zip(keyed, keyed[1:], strict=False) if a != b]


def check_safe(keys, result, span):
    """Every unread page lies between two read pages of one key (read key-less pages between
    them aside), and at most `span` pages are left unread in a row."""
    read = sorted(result.read)
    keyed = [i for i in read if keys[i] is not None]
    for low, high in zip(read, read[1:], strict=False):
        if high - low > 1:
            assert high - low - 1 <= span, (low, high)  # pages left unread in a row
            left = max(i for i in keyed if i <= low)
            right = min(i for i in keyed if i >= high)
            assert keys[left] == keys[right], (low, high)


def test_long_runs_are_closed_with_few_reads():
    keys = pages(("A", 200), ("B", 300), ("C", 500))
    result = run(keys, max_span=1000)
    assert list(result.cuts) == [200, 500]
    assert len(result.read) < 60  # about 2 log2(L) per run instead of 1000
    check_safe(keys, result, 1000)


def test_one_page_documents_are_all_found():
    keys = [f"F{i}" for i in range(40)]
    result = run(keys)
    assert list(result.cuts) == list(range(1, 40))
    assert len(result.read) == 40  # nothing to skip: every page is its own run


def test_tekrar_longer_than_the_span_is_found():
    keys = pages(("X", 6), ("Y", 5), ("X", 6))
    result = run(keys, max_span=4)
    assert list(result.cuts) == [6, 11]
    check_safe(keys, result, 4)


def test_tekrar_within_one_gap_is_the_known_risk_and_the_span_bounds_it():
    keys = pages(("X", 4), ("Y", 1), ("X", 12))
    wide = run(keys, max_span=16)  # 1, 3, 7, 15 read after 0: all X, so page 4 is not read
    assert 4 not in wide.read and list(wide.cuts) == []
    narrow = run(keys, max_span=0)  # span 0: nothing left unread, as a full read
    assert list(narrow.cuts) == [4, 5] and len(narrow.read) == len(keys)


def test_key_less_pages_read_on_and_never_split_a_run():
    keys = pages(("A", 5), (None, 1), ("A", 10), ("B", 6))
    result = run(keys, max_span=8)
    assert list(result.cuts) == [16]
    check_safe(keys, result, 8)


def test_a_key_less_cover_page_before_a_new_firm():
    keys = pages(("A", 9), (None, 1), ("B", 9))
    result = run(keys, max_span=8)
    assert list(result.cuts) == [10] and 9 in result.read and 10 in result.read
    check_safe(keys, result, 8)


def test_a_key_less_stretch_longer_than_the_lookahead():
    keys = pages(("A", 4), (None, 6), ("A", 4))
    result = run(keys, max_span=20, lookahead=2)
    assert list(result.cuts) == []
    check_safe(keys, result, 20)


def test_ties_in_the_order_key_change_nothing_about_correctness():
    # many documents scanned in the same second: the order is a tie-break, the cuts are content
    rng = random.Random(3)
    keys = pages(*[(f"F{i}", rng.randint(1, 4)) for i in range(60)])
    result = run(keys, max_span=6)
    assert list(result.cuts) == true_cuts(keys)
    check_safe(keys, result, 6)


def test_a_hint_on_the_cut_pins_it_in_two_reads():
    keys = pages(("A", 37), ("B", 20))
    hints = [0.0] * len(keys)
    hints[37] = 1.0
    plain = run(keys, max_span=64)
    hinted = run(keys, max_span=64, hints=hints)
    assert list(plain.cuts) == list(hinted.cuts) == [37]
    assert len(hinted.read) < len(plain.read)


def test_a_wrong_hint_never_makes_a_cut():
    keys = pages(("A", 30))
    hints = [0.0] * 30
    hints[11] = hints[23] = 5.0
    result = run(keys, max_span=64, hints=hints)
    assert list(result.cuts) == []


def test_hints_can_be_turned_off():
    keys = pages(("A", 37), ("B", 20))
    hints = [0.0] * len(keys)
    hints[37] = 1.0
    off = split_runs(len(keys), keys.__getitem__,
                     options=SplitOptions(fast=True, max_span=64, hints=False), hints=hints)
    assert off.read == run(keys, max_span=64).read


@pytest.mark.parametrize("seed", range(40))
def test_any_hidden_document_longer_than_the_span_is_found(seed):
    rng = random.Random(100 + seed)
    span = rng.choice((1, 2, 4, 6))
    runs = []
    for i in range(rng.randint(3, 20)):
        runs.append((rng.choice(("X", "Y", "Z")) if i % 2 else f"F{i}", rng.randint(span + 1,
                                                                                    span + 9)))
    keys = pages(*runs)
    result = run(keys, max_span=span)
    assert list(result.cuts) == true_cuts(keys)


@pytest.mark.parametrize("seed", range(30))
def test_random_batches_match_the_true_cuts(seed):
    rng = random.Random(seed)
    span = rng.choice((4, 8, 16, 64))
    runs = []
    for i in range(rng.randint(1, 40)):
        runs.append((f"F{i}", rng.choice((1, 1, 2, 3, 5, 8, 20, 60))))
        if rng.random() < 0.15:
            runs.append((None, 1))
    keys = pages(*runs)
    result = run(keys, max_span=span, lookahead=rng.randint(0, 3))
    check_safe(keys, result, span)
    # firms never repeat here, so the fast split finds exactly the full read's cuts
    assert list(result.cuts) == true_cuts(keys)


def reads_for(lengths, span):
    keys = pages(*[(f"F{i}", n) for i, n in enumerate(lengths)])
    return len(run(keys, max_span=span).read), len(keys)


def test_reads_grow_with_the_number_of_documents_not_pages():
    long_reads, long_pages = reads_for([100] * 10, span=1000)  # 10 docs, 1000 pages
    short_reads, short_pages = reads_for([5] * 200, span=1000)  # 200 docs, 1000 pages
    assert long_pages == short_pages == 1000
    d, n = 10, 1000
    assert long_reads <= 3 * d * math.log2(n / d) + 2 * d  # O(D log(N/D))
    assert long_reads < 0.15 * n
    assert short_reads < 0.45 * n  # alike lengths: about 2 reads per document


def test_irregular_lengths_stay_near_the_lower_bound():
    rng = random.Random(11)
    lengths = [rng.randint(1, 60) for _ in range(40)]
    reads, n = reads_for(lengths, span=10_000)
    bound = math.log2(math.comb(n - 1, len(lengths) - 1))  # no method needs fewer, on average
    assert bound <= reads <= 3 * bound


def test_prediction_off_is_the_plain_gallop():
    keys = pages(*[(f"F{i}", 5) for i in range(50)])
    on = run(keys, max_span=30)
    off = run(keys, max_span=30, predict=False)
    assert on.cuts == off.cuts and len(on.read) < len(off.read)


def test_hints_on_most_pages_are_ignored():
    keys = pages(("A", 37), ("B", 20))
    everywhere = [1.0] * len(keys)
    assert run(keys, max_span=64, hints=everywhere).read == run(keys, max_span=64).read


def test_a_key_less_page_at_full_stride_reads_on_for_a_key():
    # the gallop reaches full stride (span) on a long run; a blank page sits where it lands
    keys = pages(("A", 40))
    keys[12] = None  # probes from 0 at span 4: 1, 3, 7, 12 -> blank, so 13 is read next
    result = run(keys, max_span=4, lookahead=2, predict=False)
    assert 12 in result.read and 13 in result.read
    assert list(result.cuts) == []
    # it closed the gap on page 13 instead of binary searching back from the blank
    assert not {9, 10, 11} <= result.read
    check_safe(keys, result, 4)
