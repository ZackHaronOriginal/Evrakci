"""Fast split ("Hızlı bölme"): find where the run key changes without reading every page.

In the chosen page order a document is one unbroken run of pages with the same key, so the
cuts can be searched for instead of read past. From the first page of a run the search
gallops (reads 1, 2, 4, 8 ... pages ahead, Bentley and Yao's unbounded search) while the key
stays the same, and when it changes, a binary search pins the cut between two neighbouring
pages. A run of L pages costs about 2 log2 L reads instead of L; D runs over N pages cost
O(D log(N/D)) reads, the information-theoretic lower bound for finding D-1 cuts among N-1
places (see docs/superpowers/specs/2026-12-18-fast-split-design.md).

Guards, so the search never says less than a full read would:

- **Max span.** At most `max_span` pages in a row are left unread, and only between two read
  pages of the same key. Another firm's document hidden inside (firm X, Y, X: "tekrar") can
  only be missed if it fits wholly inside such a gap: one longer than `max_span` pages is
  always found. 0 reads every page.
- **Key-less pages.** A probe on a page without a usable key (a cover page, a blank, an
  unreadable or doubtful key) reads the next pages, up to `lookahead`, for one that has a key.
- **Prediction.** Documents of a batch tend to be alike, so a run is first probed where it
  would end if it were as long as the run before, then on the page after: 2 reads per
  document when the guess is right, the gallop when it is not.
- **Hints.** A likely boundary (a new scanned file starts, a big gap in time) is probed first
  inside a binary search. A hint only chooses where to read; it never makes a cut.

Pure: the pages are indices and the key of a page comes from the `key_at` callback, which
is what reads it (and counts the read). Nothing here knows OCR, templates or the job.
"""

from __future__ import annotations

from collections.abc import Callable, Hashable, Sequence
from dataclasses import dataclass

__all__ = ["DEFAULT_LOOKAHEAD", "DEFAULT_MAX_SPAN", "SplitOptions", "SplitResult", "split_runs"]

DEFAULT_MAX_SPAN = 5  # pages left unread in a row at most; a longer hidden document is found
DEFAULT_LOOKAHEAD = 3  # pages read after a key-less probe, looking for a key
HINT_SHARE = 0.25  # hints on more than this share of the pages are ignored


@dataclass(frozen=True)
class SplitOptions:
    """The fast split's settings (Değere göre böl, `evrakci is grupla --hizli`)."""

    fast: bool = False  # off: every page is read, as before
    max_span: int = DEFAULT_MAX_SPAN  # pages left unread in a row at most (0: read all)
    lookahead: int = DEFAULT_LOOKAHEAD  # after a key-less probe, read up to this many more
    hints: bool = True  # probe likely boundaries (a new file starts) first
    predict: bool = True  # first probe where the run would end if as long as the last one

    def __post_init__(self) -> None:
        if self.max_span < 0:
            raise ValueError("max_span must not be negative")
        if self.lookahead < 0:
            raise ValueError("lookahead must not be negative")


@dataclass(frozen=True)
class SplitResult:
    read: frozenset[int]  # the pages that were read (probed)
    cuts: tuple[int, ...]  # first pages of runs whose key differs from the run before


Key = Hashable | None


def split_runs(
    count: int,
    key_at: Callable[[int], Key],
    same: Callable[[Hashable, Hashable], bool] | None = None,
    options: SplitOptions | None = None,
    hints: Sequence[float] | None = None,
) -> SplitResult:
    """Search the cuts of pages 0 .. count-1. `key_at(i)` reads page i and gives its run key,
    or None when it has no usable key; it is called at most once per page. `same` says two
    keys are one firm (default: equal). `hints[i]` > 0 says a cut before page i is likely
    (bigger: likelier); used only when `options.hints` is on.

    Every page left unread lies between two read pages that have the same key and are at most
    `options.max_span` + 1 pages apart; every page with no usable key that was probed is read.
    """
    same = same or (lambda a, b: a == b)
    options = options or SplitOptions(fast=True)
    known: dict[int, Key] = {}
    span, ahead = options.max_span + 1, options.lookahead  # span: the furthest probe step
    weight = hints if (hints is not None and options.hints) else None
    if weight is not None and sum(1 for w in weight if w > 0) > count * HINT_SHARE:
        weight = None  # a hint on most pages (one file per page) tells nothing

    def probe(i: int) -> Key:
        if i not in known:
            known[i] = key_at(i)
        return known[i]

    def matches(i: int, key: Hashable) -> bool:
        k = probe(i)
        return k is not None and same(k, key)

    def keyed_after(i: int, limit: int) -> int | None:
        """The first page after i (up to `limit`, at most `ahead` pages on) with a key."""
        for j in range(i + 1, min(limit, i + ahead) + 1):
            if probe(j) is not None:
                return j
        return None

    def pin(low: int, high: int, key: Hashable) -> int:
        """Pages low and high are read; low has `key`, high does not (or has no key). The
        first page after low that does not have `key`, by binary search."""
        while high - low > 1:
            middle = (low + high) // 2
            if weight is not None:
                likely = max(range(low + 1, high + 1), key=lambda i: (weight[i], -abs(i - middle)))
                if weight[likely] > 0 and likely - 1 > low and likely not in known:
                    # a likely cut before `likely`: read both sides of it
                    if not matches(likely, key):
                        high = likely
                        if matches(likely - 1, key):
                            low = likely - 1
                        else:
                            high = likely - 1
                        continue
                    low = likely
                    continue
            if matches(middle, key):
                low = middle
            else:
                high = middle
        return high

    cuts: list[int] = []
    last = count - 1
    before: Hashable | None = None  # the key of the run before
    length = 1  # the length of the run before (1: none yet)
    i = 0
    while i < count:
        key = probe(i)
        if key is None:  # a page without a key belongs to no run by itself: go on
            i += 1
            continue
        if before is not None and not same(before, key):
            cuts.append(i)
        before = key
        low, step = i, 1  # low: the last page read in this run
        # documents of a batch tend to be alike: first read where this one would end if it
        # were as long as the last one, then the page after it (2 reads when that is right)
        guess = min(length, span) if options.predict else 1
        while low < last:
            high = min(low + (guess - 1 if guess > 1 else step), last, low + span)
            k = probe(high)
            if k is not None and same(k, key):
                low, step = high, (1 if guess > 1 else step * 2)
                guess = 0
                continue
            guess = 0
            if k is None:  # read on for a key; the same key closes the gap (the pages
                j = keyed_after(high, last)  # read on are read: the gap stays before high)
                if j is not None and same(probe(j), key):
                    low = j
                    continue
            break
        else:
            break  # the run reaches the last page
        start, i = i, pin(low, high, key)
        length = i - start
    return SplitResult(frozenset(known), tuple(cuts))
