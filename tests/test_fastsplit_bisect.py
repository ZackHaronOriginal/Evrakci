"""Binary segmentation (`bisect_runs`): the default fast split, trusting the range rule."""

import random

import pytest
from test_fastsplit import pages, true_cuts

from evrakci.pipeline.fastsplit import bisect_runs


def bisect(keys, lookahead=3):
    reads, rounds = [], []

    def keys_at(batch):
        rounds.append(list(batch))
        reads.extend(batch)
        return [keys[i] for i in batch]

    result = bisect_runs(len(keys), keys_at, lookahead=lookahead)
    assert len(reads) == len(set(reads)) == len(result.read)  # each page read at most once
    return result, rounds


def test_one_firm_reads_only_the_first_and_last_page():
    result, rounds = bisect(pages(("A", 286)))
    assert result.read == {0, 285} and result.cuts == () and len(rounds) == 1


def test_two_firms_on_286_pages_take_about_ten_reads():
    keys = pages(("A", 150), ("B", 136))
    result, _ = bisect(keys)
    assert list(result.cuts) == true_cuts(keys) == [150]
    assert len(result.read) <= 11


def test_three_firms_on_286_pages_take_about_eighteen_reads():
    keys = pages(("A", 60), ("B", 170), ("C", 56))
    result, _ = bisect(keys)
    assert list(result.cuts) == true_cuts(keys) == [60, 230]
    assert len(result.read) <= 19


def test_the_probes_of_one_round_are_read_together():
    keys = pages(("A", 40), ("B", 40), ("C", 40), ("D", 40))
    result, rounds = bisect(keys)
    assert list(result.cuts) == true_cuts(keys)
    assert max(len(r) for r in rounds) > 1  # independent halves share a round
    assert len(rounds) < len(result.read)


def test_a_key_less_probe_reads_its_nearest_neighbour_instead():
    keys = pages(("A", 50), ("B", 50))
    keys[50] = None  # the middle (a cover page) has no key
    result, _ = bisect(keys)
    assert list(result.cuts) == [51] and 51 in result.read


def test_a_range_with_no_key_at_all_is_read_whole():
    keys = pages(("A", 3), (None, 10), ("B", 3))
    result, _ = bisect(keys, lookahead=2)
    assert list(result.cuts) == [13]
    assert set(range(3, 14)) <= result.read


def test_key_less_first_and_last_pages_start_from_the_nearest_keyed_ones():
    keys = pages((None, 2), ("A", 30), ("B", 30), (None, 2))
    result, _ = bisect(keys)
    assert list(result.cuts) == [32]


@pytest.mark.parametrize("seed", range(20))
def test_random_batches_match_the_true_cuts(seed):
    rng = random.Random(seed)
    firms = rng.randint(1, 20)
    keys = pages(*[(f"F{i}", rng.randint(1, 40)) for i in range(firms)])
    result, _ = bisect(keys)
    assert list(result.cuts) == true_cuts(keys)


def test_twenty_firms_on_286_pages_stay_near_the_bound():
    rng = random.Random(1)
    lengths = [14] * 19 + [20]
    rng.shuffle(lengths)
    keys = pages(*[(f"F{i}", n) for i, n in enumerate(lengths)])
    result, _ = bisect(keys)
    assert list(result.cuts) == true_cuts(keys) and len(result.read) <= 100  # of 286


def test_empty_and_key_less_ranges():
    assert bisect([])[0].read == frozenset()
    result, _ = bisect([None] * 5)
    assert result.cuts == () and result.read == set(range(5))


def test_key_less_pages_around_the_middle_are_stepped_over_not_read_whole():
    # most pages of a firm's file have no key (ID copies, contracts): only a few carry one
    keys = [None] * 286
    for i in range(0, 150, 25):
        keys[i] = "A"
    for i in range(160, 286, 25):
        keys[i] = "B"
    keys[285] = "B"
    result, _ = bisect(keys)
    assert list(result.cuts) == [160]
    assert len(result.read) < 120  # far from all 286
