"""Which firm each page belongs to (spec 2026-12-17 section 13.1).

Every value of a role variable (a key such as a registry number, or a firm name) is a node,
named by its variable and its comparison key; nodes read together on one page are joined
(union-find), so a firm's keys and names end up in one group even if no page shows all of them.
Guards keep one misread value from tying two firms together. `place` then lays the firms along
the creation order (sandwich and neighbour rules); it never moves a page.

Pure data work: no job, no template, no field names.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field

from evrakci.pipeline.templates.keys import compare_key, distance

__all__ = ["BRIDGE", "NEAR_MISS", "TWO_KEYS", "FirmLinks", "PageKeys", "Placement", "RoleValue",
           "link_firms", "place", "role_key"]

TWO_KEYS = "Bu sayfada iki firmanın anahtarı var"
BRIDGE = "Bu sayfa iki firmayı birleştiriyor"


@dataclass(frozen=True)
class RoleValue:
    """One value of a page for a variable with a role."""

    variable: str  # the variable's key
    name: bool  # True: a firm name ("Firma adı"); False: a key ("Gruplama anahtarı")
    text: str  # the stored value, or for a flagged value its best reading
    confidence: float
    flagged: bool
    fits: bool = True  # passes the variable's shapes (or it has none)
    chars: int = 0  # compare only this many first characters (0: all)


def role_key(value: RoleValue, equivalents: Sequence[tuple[str, str]]) -> str:
    """The comparison key of a role value: its first `chars` letters and digits, if set."""
    ck = compare_key(value.text, equivalents) if value.text else ""
    return ck[:value.chars] if value.chars else ck


@dataclass(frozen=True)
class PageKeys:
    page_id: str
    values: tuple[RoleValue, ...] = ()


@dataclass
class _Page:
    anchor: int | None = None  # a node of the page's group
    strong: bool = False  # placed by a trusted key
    names: dict[str, str] = field(default_factory=dict)  # variable -> compare key (any name)
    trusted_names: dict[str, str] = field(default_factory=dict)
    loose_key: bool = False  # it has a key reading, but no trusted one
    looked_up: bool = False  # placed only by looking an untrusted value up
    trusted: dict[str, tuple[str, str]] = field(default_factory=dict)  # var -> (ck, text)


@dataclass(frozen=True)
class FirmLinks:
    """The result of `link_firms`. Firm numbers start at 1, by first page in the given order."""

    firms: dict[str, int | None]  # page id -> firm (None: no firm, or only a keyless name)
    strong: frozenset[str]  # pages placed by a trusted key
    conflicts: dict[str, str]  # page id -> why a join was refused
    names: dict[str, dict[str, str]]  # page id -> {variable: compare key} of its names
    trusted_names: dict[str, dict[str, str]]
    loose_keys: frozenset[str]  # pages whose only key readings are not trusted
    labels: dict[int, str]  # firm -> a text staff recognise it by (its first key, else name)
    looked_up: frozenset[str] = frozenset()  # pages placed only by an untrusted lookup
    # page id -> {variable: (compare key, text)} of its trusted values (keys and names)
    trusted: dict[str, dict[str, tuple[str, str]]] = field(default_factory=dict)

    def firm_of(self, page_id: str) -> int | None:
        return self.firms.get(page_id)


_NAMES = "\0names"  # the node space every firm-name variable shares


def _space(value: RoleValue) -> str:
    return _NAMES if value.name else value.variable


class _Links:
    def __init__(self, tolerance: int) -> None:
        self.tolerance = tolerance
        self.parent: list[int] = []
        self.texts: list[str] = []
        self.by_variable: dict[str, list[tuple[str, int]]] = {}  # variable -> [(ck, node)]
        self.keys: dict[int, dict[str, int]] = {}  # root -> {key variable: node}
        self.pages: dict[int, int] = {}  # root -> pages that rest on the group

    def find(self, node: int) -> int:
        while self.parent[node] != node:
            self.parent[node] = self.parent[self.parent[node]]
            node = self.parent[node]
        return node

    def lookup(self, value: RoleValue, ck: str, limit: int | None = None) -> int | None:
        """The node this comparison key is among the value's variable (all firm names count as
        one: the same name under "Ünvan" and "Eski ünvan" is one firm): the same text, else the
        first one made within the tolerance (or `limit`)."""
        limit = self.tolerance if limit is None else limit
        nodes = self.by_variable.get(_space(value), [])
        for known, node in nodes:
            if known == ck:
                return node
        for known, node in nodes:
            if distance(known, ck) <= limit:
                return node
        return None

    def node(self, value: RoleValue, ck: str) -> int:
        found = self.lookup(value, ck)
        if found is not None:
            return found
        node = len(self.parent)
        self.parent.append(node)
        self.texts.append(value.text)
        self.by_variable.setdefault(_space(value), []).append((ck, node))
        self.keys[node] = {} if value.name else {value.variable: node}
        self.pages[node] = 0
        return node

    def merge(self, a: int, b: int) -> str | None:
        """Join the groups of a and b; the reason when it is refused (safeguards 2 and 4)."""
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return None
        ka, kb = self.keys[ra], self.keys[rb]
        if any(var in ka and ka[var] != node for var, node in kb.items()):
            return TWO_KEYS
        if self.pages[ra] >= 2 and self.pages[rb] >= 2:
            return BRIDGE
        root, other = min(ra, rb), max(ra, rb)  # the older group stays the root
        self.parent[other] = root
        self.keys[root] = {**ka, **kb}  # no key variable is in both (checked above)
        self.pages[root] += self.pages.pop(other)
        del self.keys[other]
        return None


def _trusted(value: RoleValue, ck: str, min_confidence: float) -> bool:
    return (bool(ck) and not value.flagged and value.fits
            and value.confidence >= min_confidence)


NEAR_MISS = 1  # a value that breaks its rules links only this many characters off


def _look_up(links: _Links, state: dict[str, _Page],
             loose: dict[str, list[tuple[RoleValue, str]]]) -> None:
    """Untrusted values only look a group up; they never make one, so they never cut. A value
    that fits its rules finds a trusted value within the tolerance, or the same value read
    unsure on a page that is already placed (two pages agree). A value that breaks its rules
    counts only when it is a near miss (NEAR_MISS) of either. Repeated until nothing moves:
    a page placed this way lends its unsure values to the next."""
    near = min(NEAR_MISS, links.tolerance)
    agreed: list[tuple[str, str, int]] = []  # (node space, ck, node) of placed unsure values

    def lend(pid: str) -> None:
        agreed.extend((_space(value), ck, state[pid].anchor)
                      for value, ck in loose.get(pid, []) if value.fits)

    for pid in loose:
        if state[pid].anchor is not None:
            lend(pid)
    moved = True
    while moved:
        moved = False
        for pid, values in loose.items():
            info = state[pid]
            if info.anchor is not None:
                continue
            for want_name in (False, True):
                groups = set()
                for value, ck in values:
                    if value.name != want_name:
                        continue
                    limit = links.tolerance if value.fits else near
                    if (node := links.lookup(value, ck, limit)) is not None:
                        groups.add(links.find(node))
                    groups.update(links.find(node) for space, known, node in agreed
                                  if space == _space(value)
                                  and (known == ck if value.fits
                                       else distance(known, ck) <= near))
                if len(groups) == 1:
                    info.anchor = groups.pop()
                    info.looked_up = moved = True
                    lend(pid)
                    break


def link_firms(pages: Sequence[PageKeys], tolerance: int,
               equivalents: Sequence[tuple[str, str]], min_confidence: float) -> FirmLinks:
    """Link the pages into firms, in the given (creation) order. Only trusted values (unflagged,
    confident, fitting their shapes) make or join nodes; the others only look a group up."""
    links = _Links(tolerance)
    state: dict[str, _Page] = {}
    conflicts: dict[str, str] = {}
    loose: dict[str, list[tuple[RoleValue, str]]] = {}
    for page in pages:
        info = state[page.page_id] = _Page()
        keys: list[tuple[RoleValue, str]] = []
        names: list[tuple[RoleValue, str]] = []
        for value in page.values:
            ck = role_key(value, equivalents)
            if not ck:
                continue
            if value.name:
                info.names.setdefault(value.variable, ck)
            if _trusted(value, ck, min_confidence):
                info.trusted.setdefault(value.variable, (ck, value.text))
                (names if value.name else keys).append((value, ck))
                if value.name:
                    info.trusted_names.setdefault(value.variable, ck)
            else:
                loose.setdefault(page.page_id, []).append((value, ck))
        refused: list[str] = []
        if keys:
            nodes = [links.node(value, ck) for value, ck in keys]
            for node in nodes[1:]:
                why = links.merge(nodes[0], node)
                if why:
                    refused.append(why)
            # Keys of two firms on one page: the newest group, as a key that appears with
            # another firm's key is more likely to start the next firm than to belong to it.
            info.anchor = max(links.find(node) for node in nodes)
            info.strong = True
            for value, ck in names:
                found = links.lookup(value, ck)
                if found is None:
                    links.merge(info.anchor, links.node(value, ck))
                elif links.find(found) != links.find(info.anchor):
                    if links.keys[links.find(found)]:  # names never join two keyed firms
                        refused.append(BRIDGE)
                    elif why := links.merge(info.anchor, found):
                        refused.append(why)
        elif names:
            found = [links.lookup(value, ck) for value, ck in names]
            groups = {links.find(node) for node in found if node is not None}
            if len(groups) <= 1:
                anchor = next(iter(groups), None)
                for (value, ck), node in zip(names, found, strict=True):
                    if node is None:
                        made = links.node(value, ck)
                        if anchor is None:
                            anchor = made
                        else:
                            links.merge(anchor, made)
                info.anchor = anchor
            # names of two groups: left for the neighbour rule, nothing joined
        info.loose_key = not keys and any(
            not value.name for value, _ in loose.get(page.page_id, []))
        if refused:
            conflicts[page.page_id] = refused[0]
        if info.anchor is not None:
            links.pages[links.find(info.anchor)] += 1
    _look_up(links, state, loose)
    keyed = any(links.keys.values())
    numbers: dict[int, int] = {}
    firms: dict[str, int | None] = {}
    for page in pages:
        info = state[page.page_id]
        root = links.find(info.anchor) if info.anchor is not None else None
        if root is None or (keyed and not links.keys[root]):
            firms[page.page_id] = None  # a name no key was ever read with: neighbour rule
            continue
        firms[page.page_id] = numbers.setdefault(root, len(numbers) + 1)
    labels = {}
    for root, number in numbers.items():
        first = min(links.keys[root].values(), default=root)
        labels[number] = links.texts[first]
    return FirmLinks(
        firms, frozenset(pid for pid, info in state.items() if info.strong), conflicts,
        {pid: info.names for pid, info in state.items()},
        {pid: info.trusted_names for pid, info in state.items()},
        frozenset(pid for pid, info in state.items() if info.loose_key), labels,
        frozenset(pid for pid, info in state.items() if info.looked_up),
        {pid: info.trusted for pid, info in state.items()})


@dataclass(frozen=True)
class Placement:
    firms: tuple[int | None, ...]  # per page of the range: its firm after the rules
    # name-only pages the neighbour rule could not place, and pages whose untrusted lookup
    # named a firm that is not on the page before or after them
    unplaced: frozenset[str]


def _voted_names(links: FirmLinks, page_ids: Sequence[str], firms: list[int | None],
                 at: int, step: int) -> list[str]:
    """The voted names (one per name variable) of the run of `firms[at]` around `at`, walking
    by `step` over its pages and pages without a firm."""
    firm = firms[at]
    counts: dict[str, Counter[str]] = {}
    i = at
    while 0 <= i < len(firms) and firms[i] in (firm, None):
        if firms[i] == firm:
            for var, ck in links.trusted_names.get(page_ids[i], {}).items():
                counts.setdefault(var, Counter())[ck] += 1
        i += step
    return [counter.most_common(1)[0][0] for counter in counts.values()]


def _gap(names: Sequence[str], voted: Sequence[str]) -> int | None:
    return min((distance(a, b) for a in names for b in voted), default=None)


def place(page_ids: Sequence[str], links: FirmLinks, tolerance: int) -> Placement:
    """The firm of each page of one unbroken stretch, in creation order.

    Sandwich: between two pages of firm X, every page belongs to X unless a trusted key of
    another firm stands between them. Neighbour rule: a name-only page with no firm joins the
    run before or after it whose voted names are within the tolerance, when only one is."""
    firms = [links.firm_of(pid) for pid in page_ids]
    # An untrusted reading never starts a document by itself (spec section 5.2): it keeps the
    # firm it looked up only when the page before or after it has that firm.
    dropped = {k for k, pid in enumerate(page_ids) if pid in links.looked_up
               and firms[k] not in {firms[i] for i in (k - 1, k + 1)
                                    if 0 <= i < len(firms) and page_ids[i] not in links.looked_up}}
    for k in dropped:
        firms[k] = None
    open_: dict[int, int] = {}  # firm -> its last page index not closed by another firm's key
    for j, pid in enumerate(page_ids):
        firm = firms[j]
        if firm is None:
            continue
        if pid in links.strong:
            open_ = {f: i for f, i in open_.items() if f == firm}
        i = open_.get(firm)
        if i is not None and j - i > 1:
            for k in range(i + 1, j):
                firms[k] = firm
            open_ = {f: last for f, last in open_.items() if f == firm or last < i}
        open_[firm] = j
    unplaced = {page_ids[k] for k in dropped if firms[k] is None}
    for k, pid in enumerate(page_ids):
        names = list(links.names.get(pid, {}).values())
        if firms[k] is not None or not names or k in dropped:
            continue
        before = next((i for i in range(k - 1, -1, -1) if firms[i] is not None), None)
        after = next((i for i in range(k + 1, len(firms)) if firms[i] is not None), None)
        gaps = []
        for at, step in ((before, -1), (after, 1)):
            gap = None if at is None else _gap(names, _voted_names(links, page_ids, firms,
                                                                    at, step))
            gaps.append(gap is not None and gap <= tolerance)
        if gaps[0] != gaps[1]:
            firms[k] = firms[before] if gaps[0] else firms[after]
        else:
            unplaced.add(pid)
    return Placement(tuple(firms), frozenset(unplaced))
