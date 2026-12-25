"""How many pages are read at once, and reading side by side with the results in order."""

import threading
import time

import pytest

from evrakci.pipeline import readers
from evrakci.pipeline.fastsplit import SplitOptions
from evrakci.pipeline.readers import default_workers, free_memory_mb, in_order


@pytest.mark.parametrize(("processors", "free", "workers"), [
    (1, 8000, 1), (2, 8000, 1), (4, 8000, 3), (8, 8000, 6),
    (16, 16000, 14), (20, 16000, 18),  # a strong computer is used, not capped
    (16, None, 14),  # the system does not say how much memory is free
    (4, 1600, 2), (16, 2048, 4), (16, 500, 1),  # little free memory
])
def test_the_reader_count_follows_the_computer(monkeypatch, processors, free, workers):
    monkeypatch.setattr(readers, "processors", lambda: processors)
    monkeypatch.setattr(readers, "free_memory_mb", lambda: free)
    assert default_workers() == workers == SplitOptions().workers


def test_this_computer_says_what_it_has():
    assert readers.processors() >= 1
    assert free_memory_mb() is None or free_memory_mb() > 0


@pytest.mark.parametrize("workers", [1, 4])
def test_results_come_in_the_order_of_the_items(workers):
    def read(n):
        time.sleep(0.002 * (n % 3))
        return n * n

    assert list(in_order(range(30), read, workers)) == [n * n for n in range(30)]


@pytest.mark.parametrize("workers", [1, 4])
def test_a_stop_begins_nothing_new_and_keeps_what_was_begun(workers):
    for _ in range(20):  # the threads take turns differently each time
        begun, late, stop = [], [], threading.Event()

        def read(n, begun=begun, late=late, stop=stop):
            if stop.is_set():
                late.append(n)  # it had begun, or one after it had, just before the stop
            begun.append(n)
            if n == 5:
                stop.set()
            time.sleep(0.001)
            return n

        got = list(in_order(range(100), read, workers, stop.is_set))
        assert got == sorted(begun) == list(range(len(got)))
        assert 6 <= len(got) < 100 and len(late) < workers


def test_a_stop_while_the_caller_is_busy_begins_nothing_new():
    begun, stop = [], threading.Event()

    def read(n):
        begun.append(n)
        if n:
            stop.wait(5)
        return n

    outcomes = in_order(range(100), read, 2, stop.is_set)
    assert next(outcomes) == 0  # the caller now has it, and items 1 and 2 are being read
    while len(begun) < 3:
        time.sleep(0.001)
    stop.set()
    time.sleep(0.05)
    assert sorted(begun) == [0, 1, 2]
    assert list(outcomes) == [1, 2]


def test_an_error_comes_in_its_turn_and_leaves_no_reader_running():
    running = []

    def read(n):
        running.append(n)
        time.sleep(0.005)
        running.remove(n)
        if n == 3:
            raise RuntimeError("üç")
        return n

    got = []
    with pytest.raises(RuntimeError, match="üç"):
        for n in in_order(range(50), read, 4):
            got.append(n)
    assert got == [0, 1, 2] and not running
