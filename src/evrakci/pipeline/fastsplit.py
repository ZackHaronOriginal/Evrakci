"""Fast split ("Hızlı bölme"): find where the run key changes without reading every page.

The default is `bisect_runs`: binary segmentation over the whole range, trusting the range
rule (a firm's pages are one unbroken run), with the probes of a round read in parallel. The
gallop below (`split_runs`) is kept for when the range rule is not trusted (`bisect` off).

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

from collections.abc import Callable, Hashable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from itertools import islice, zip_longest

from evrakci.pipeline.readers import default_workers

__all__ = ["DEFAULT_LOOKAHEAD", "DEFAULT_MAX_SPAN", "DIFFERENT", "SAME", "UNKNOWN", "SplitOptions",
           "SplitResult", "bisect_runs", "split_runs"]

DEFAULT_MAX_SPAN = 5  # pages left unread in a row at most; a longer hidden document is found
DEFAULT_LOOKAHEAD = 3  # pages read after a key-less probe, looking for a key
LOOK_ON = 64  # pages the step-by-step search names ahead: more than any computer reads at once
HINT_SHARE = 0.25  # hints on more than this share of the pages are ignored


@dataclass(frozen=True)
class SplitOptions:
    """The fast split's settings (Değere göre böl, `evrakci is grupla --hizli`)."""

    fast: bool = True  # off: every page is read
    # on: binary segmentation over the whole range (`bisect_runs`), trusting the range rule;
    # off: the gallop with `max_span`, `hints` and `predict` (`split_runs`)
    bisect: bool = True
    max_span: int = DEFAULT_MAX_SPAN  # pages left unread in a row at most (0: read all)
    lookahead: int = DEFAULT_LOOKAHEAD  # after a key-less probe, read up to this many more
    hints: bool = True  # probe likely boundaries (a new file starts) first
    predict: bool = True  # first probe where the run would end if as long as the last one
    # pages read at once, set from the computer
    workers: int = field(default_factory=default_workers)

    def __post_init__(self) -> None:
        if self.max_span < 0:
            raise ValueError("max_span must not be negative")
        if self.lookahead < 0:
            raise ValueError("lookahead must not be negative")
        if self.workers < 1:
            raise ValueError("workers must be at least 1")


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
    expect: Callable[[list[int]], None] | None = None,
) -> SplitResult:
    """Search the cuts of pages 0 .. count-1. `key_at(i)` reads page i and gives its run key,
    or None when it has no usable key; it is called at most once per page. `same` says two
    keys are one firm (default: equal). `hints[i]` > 0 says a cut before page i is likely
    (bigger: likelier); used only when `options.hints` is on.

    Every page left unread lies between two read pages that have the same key and are at most
    `options.max_span` + 1 pages apart; every page with no usable key that was probed is read.

    The search asks for one page at a time. `expect` is told, before each, the pages it may
    ask for next, likeliest first, so that they can be read meanwhile; as in `bisect_runs`
    this changes neither the pages asked for nor the cuts.
    """
    same = same or (lambda a, b: a == b)
    options = options or SplitOptions(fast=True)
    known: dict[int, Key] = {}
    last = count - 1
    span, ahead = options.max_span + 1, options.lookahead  # span: the furthest probe step
    weight = hints if (hints is not None and options.hints) else None
    if weight is not None and sum(1 for w in weight if w > 0) > count * HINT_SHARE:
        weight = None  # a hint on most pages (one file per page) tells nothing

    def probe(i: int, then: Iterable[int] = ()) -> Key:
        if i not in known:
            if expect is not None:
                expect([j for j in dict.fromkeys(then) if j not in known and j != i])
            known[i] = key_at(i)
        return known[i]

    def onward(low: int, step: int) -> Iterator[int]:
        """The probes after `low` if the key never changes."""
        while low < last:
            low = min(low + min(step, span), last)
            step = min(step * 2, span)
            yield low

    def matches(i: int, key: Hashable, then: Iterable[int] = ()) -> bool:
        k = probe(i, then)
        return k is not None and same(k, key)

    def keyed_after(i: int, limit: int) -> int | None:
        """The first page after i (up to `limit`, at most `ahead` pages on) with a key."""
        for j in range(i + 1, min(limit, i + ahead) + 1):
            if probe(j, range(j + 1, min(limit, i + ahead) + 1)) is not None:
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
            halves = [(a + b) // 2 for a, b in ((low, middle), (middle, high)) if b - a > 1]
            if matches(middle, key, halves):
                low = middle
            else:
                high = middle
        return high

    cuts: list[int] = []
    before: Hashable | None = None  # the key of the run before
    length = 1  # the length of the run before (1: none yet)
    keyless = False  # the page just read has no key
    i = 0
    while i < count:
        # after a page without a key the next one is always asked for
        key = probe(i, islice(range(i + 1, count) if keyless else onward(i, 1), LOOK_ON))
        keyless = key is None
        if keyless:  # a page without a key belongs to no run by itself: go on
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
            k = probe(high, [*islice(onward(high, 1 if guess > 1 else step * 2), LOOK_ON),
                             (low + high) // 2])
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


SAME, DIFFERENT, UNKNOWN = "same", "different", "unknown"


def bisect_runs(
    count: int,
    keys_at: Callable[[list[int]], list[Key]],
    same: Callable[[Hashable, Hashable], bool] | None = None,
    lookahead: int = DEFAULT_LOOKAHEAD,
    relation: Callable[[int, int], str] | None = None,
    expect: Callable[[list[int]], None] | None = None,
) -> SplitResult:
    """Binary segmentation of pages 0 .. count-1, trusting the range rule (a firm's pages are
    one unbroken run in the chosen order). The first and last page with a key are read; when
    they are one firm, every page between is that firm and none is read. Otherwise the middle
    is read and both halves are searched the same way, until each cut lies between two
    neighbouring read pages. D runs cost about 2 + (D - 1) log2(N / D) reads.

    `relation(i, j)` says whether two read pages are one firm: SAME, DIFFERENT (their values
    conflict) or UNKNOWN (nothing links them yet, e.g. one shows only a Mersis No and the
    other only an ünvan). It is asked again every round, as each read page can link more
    values. An UNKNOWN range is searched on like a DIFFERENT one, but never cut: between two
    neighbouring pages it is left to the grouping. Default: `same` on the keys.

    A probe page without a usable key is replaced by the nearest page with one, out from the
    middle, reading `lookahead` candidates at a time; only a range with no keyed page at all
    is read whole (the grouping places its pages). Only a firm hidden wholly inside a range
    whose ends are one firm (X, Y, X) is missed: the range rule says that does not happen.

    `keys_at` reads a batch of pages, each at most once, and gives their keys (None: no
    usable key); the probes of one round are independent, so it may read them in parallel.
    `expect` is told, before a round, the pages that may be asked for after it, likeliest
    first: whoever reads can start on them while the round's slowest page holds it up. It
    changes nothing here: the same pages are asked for with and without it.
    """
    same = same or (lambda a, b: a == b)
    known: dict[int, Key] = {}
    cuts: list[int] = []
    step = max(1, lookahead)  # key-less candidates read at once, out from the middle

    def compare(i: int, j: int) -> str:
        if relation is not None:
            return relation(i, j)
        return SAME if same(known[i], known[j]) else DIFFERENT

    def read(pages: list[int], then: Sequence[int] = ()) -> None:
        todo = sorted({i for i in pages if i not in known})
        if todo:
            if expect is not None:
                expect([i for i in dict.fromkeys(then) if i not in known and i not in todo])
            known.update(zip(todo, keys_at(todo), strict=True))

    def first_keyed(order: Sequence[int]) -> int | None:
        """The first page of `order` with a key, reading in small batches."""
        for start in range(0, len(order), step):
            batch = list(order[start:start + step])
            read(batch, order[start + step:])
            for i in batch:
                if known[i] is not None:
                    return i
        return None

    if count == 0:
        return SplitResult(frozenset(), ())
    read([0, count - 1])
    low = 0 if known[0] is not None else first_keyed(range(1, count))
    if low is None:
        return SplitResult(frozenset(known), ())
    high = count - 1 if known[count - 1] is not None else first_keyed(
        range(count - 2, low, -1)) or low

    def nearest(a: int, b: int) -> list[int]:
        """Pages strictly between a and b, nearest the middle first."""
        middle = (a + b) // 2
        out = [middle]
        for away in range(1, b - a):
            out += [i for i in (middle + away, middle - away) if a < i < b]
        return out

    def next_probes(pending: dict[tuple[int, int], list[int]], done: int) -> list[int]:
        """What may be asked for next: the middles of both halves of every open range (its
        probe has a key); where most pages read so far have no key, also the further
        candidates of the ranges, in turn."""
        halves = [(lo + hi) // 2 for (a, b), cands in pending.items()
                  for lo, hi in ((a, cands[0]), (cands[0], b)) if hi - lo > 1]
        if sum(key is None for key in known.values()) * 2 <= len(known):
            return halves
        further = zip_longest(*(cands[done:] for cands in pending.values()))
        return halves + [i for turn in further for i in turn if i is not None]

    # open ranges (a, b): both ends read with a key, not known to be one firm
    open_ranges = [(low, high)] if low != high else []
    while open_ranges:
        open_ranges = [(a, b) for a, b in open_ranges if compare(a, b) != SAME]
        probes = {(a, b): nearest(a, b) for a, b in open_ranges if b - a > 1}
        # a round: the nearest-the-middle candidate of every range; where it has no key, the
        # next `step` candidates of that range (out from the middle) are read together, and
        # so on until one has a key or the range is used up. Key-less pages cannot place a
        # cut, so a range is never read whole for want of a key near its middle.
        found: dict[tuple[int, int], int | None] = {}
        tried = 0
        pending = dict(probes)
        while pending:
            width = 1 if tried == 0 else step
            read([i for cands in pending.values() for i in cands[tried:tried + width]],
                 next_probes(pending, tried + width))
            for rng, cands in list(pending.items()):
                hit = next((i for i in cands[tried:tried + width] if known[i] is not None), None)
                if hit is not None or tried + width >= len(cands):
                    found[rng] = hit
                    del pending[rng]
            tried += width
        next_ranges = []
        for a, b in open_ranges:
            if b - a == 1:
                if compare(a, b) == DIFFERENT:
                    cuts.append(b)
                continue
            m = found.get((a, b))
            if m is None:  # every page between was read: cut where the firms differ
                last = a
                for i in range(a + 1, b + 1):
                    if known.get(i) is not None:
                        if compare(last, i) == DIFFERENT:
                            cuts.append(i)
                        last = i
                continue
            next_ranges += [(a, m), (m, b)]
        open_ranges = next_ranges
    return SplitResult(frozenset(known), tuple(sorted(cuts)))
