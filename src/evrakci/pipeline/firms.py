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

from evrakci.pipeline.templates.keys import NearKeys, bounded_distance, compare_key, distance

__all__ = ["BRIDGE", "NEAR_MISS", "TWO_KEYS", "FirmLinks", "PageKeys", "Placement", "RoleValue",
           "key_limit", "link_firms", "place", "role_key", "same_spelling"]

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


SHORT_NUMBER = 6


def key_limit(ck: str, tolerance: int) -> int:
    """How far off a key may be and still be the same: nothing for a short number, as the
    registry numbers of two firms are often one digit apart (5670, 5672)."""
    return 0 if ck.isdigit() and len(ck) <= SHORT_NUMBER else tolerance


@dataclass(frozen=True)
class PageKeys:
    page_id: str
    values: tuple[RoleValue, ...] = ()
    # trusted names of other pages found somewhere in this page's text (pipeline.mentions)
    mentions: tuple[RoleValue, ...] = ()


@dataclass
class _Page:
    anchor: int | None = None  # a node of the page's group
    strong: bool = False  # placed by a trusted key
    names: dict[str, str] = field(default_factory=dict)  # variable -> compare key (any name)
    trusted_names: dict[str, str] = field(default_factory=dict)
    loose_key: bool = False  # it has a key reading, but no trusted one
    looked_up: bool = False  # placed only by looking an untrusted value up
    mentioned: bool = False  # placed only by a name in its text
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
    mentioned: frozenset[str] = frozenset()  # pages placed only by a name in their text
    # page id -> number of its name group, for names no key was ever read with (numbered on
    # after the firms, so that `place` can make a firm of one)
    name_groups: dict[str, int] = field(default_factory=dict)
    key_variables: dict[int, frozenset[str]] = field(default_factory=dict)  # firm -> its keys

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
        self.by_variable: dict[str, dict[str, int]] = {}  # variable -> {ck: node}
        self.near_keys: dict[str, NearKeys] = {}  # variable -> the same keys, oldest first
        self.keys: dict[int, dict[str, set[int]]] = {}  # root -> {key variable: its nodes}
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
        if not value.name:
            limit = key_limit(ck, limit)
        nodes = self.by_variable.get(_space(value), {})
        if ck in nodes or limit <= 0 or not nodes:
            return nodes.get(ck)
        known = next(self.near_keys[_space(value)].near(ck, limit), None)
        return None if known is None else nodes[known]

    def near(self, value: RoleValue, ck: str, limit: int) -> set[int]:
        """The groups an untrusted key may mean: the same text's, else all within `limit` (an
        unsure 5671 may be 5670 or 5672)."""
        nodes = self.by_variable.get(_space(value), {})
        if ck in nodes:
            return {self.find(nodes[ck])}
        if limit <= 0 or not nodes:
            return set()
        return {self.find(nodes[known])
                for known in self.near_keys[_space(value)].near(ck, limit)}

    def node(self, value: RoleValue, ck: str) -> int:
        found = self.lookup(value, ck)
        if found is not None:
            return found
        node = len(self.parent)
        self.parent.append(node)
        self.texts.append(value.text)
        self.by_variable.setdefault(_space(value), {})[ck] = node
        self.near_keys.setdefault(_space(value), NearKeys()).add(ck)
        self.keys[node] = {} if value.name else {value.variable: {node}}
        self.pages[node] = 0
        return node

    def merge(self, a: int, b: int) -> str | None:
        """Join the groups of a and b; the reason when it is refused (safeguards 2 and 4)."""
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return None
        ka, kb = self.keys[ra], self.keys[rb]
        if any(var in ka and not ka[var] & nodes for var, nodes in kb.items()):
            return TWO_KEYS
        if self.pages[ra] >= 2 and self.pages[rb] >= 2:
            return BRIDGE
        self.join(ra, rb)
        return None

    def join(self, a: int, b: int) -> None:
        """Join the groups of a and b, whatever they hold."""
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return
        root, other = min(ra, rb), max(ra, rb)  # the older group stays the root
        self.parent[other] = root
        for var, nodes in self.keys.pop(other).items():
            self.keys[root].setdefault(var, set()).update(nodes)
        self.pages[root] += self.pages.pop(other)


def _trusted(value: RoleValue, ck: str, min_confidence: float) -> bool:
    return (bool(ck) and not value.flagged and value.fits
            and value.confidence >= min_confidence)


NEAR_MISS = 1  # a value that breaks its rules links only this many characters off


SAME_NAME = 20  # letters of a name two groups must share to be one firm
NAME_HEAD = 10  # its first letters, exact
NAME_PAGES = 2  # pages that must show a name before it stands for a firm by itself


def _same_name(a: str, b: str) -> bool:
    """One long name, or the start of the other (a branch adds its place, a page cuts a name
    off), at most one letter in twenty off."""
    a, b = sorted((a, b), key=len)
    if len(a) < SAME_NAME or a[:NAME_HEAD] != b[:NAME_HEAD]:
        return False
    limit = len(a) // 20
    return any(bounded_distance(a, b[:len(a) + off], limit) <= limit
               for off in range(-limit, limit + 1))


def _join_same_names(links: _Links, state: dict[str, _Page], pages: Sequence[PageKeys],
                     equivalents: Sequence[tuple[str, str]]) -> None:
    """Groups with different keys but one long trusted name are one firm: its branch has a
    registry number of its own. (A long ünvan is unique; `benzer` marks show the other key.)
    A page's name counts as read beside its label and as spelled by the names found in its
    text that start the same; a name in the text that does not may be another party's."""
    by_head: dict[str, list[tuple[str, int]]] = {}
    for page in pages:
        info = state[page.page_id]
        if info.anchor is None or not info.strong:
            continue
        own = list(info.trusted_names.values())
        spelled = [ck for value in page.mentions if (ck := role_key(value, equivalents))
                   and any(_same_name(ck[:SAME_NAME], name[:SAME_NAME]) for name in own)]
        for ck in dict.fromkeys(own + spelled):
            known = by_head.setdefault(ck[:NAME_HEAD], [])
            for other, anchor in known:
                if links.find(anchor) != links.find(info.anchor) and _same_name(ck, other):
                    links.join(anchor, info.anchor)
            if (ck, info.anchor) not in known:
                known.append((ck, info.anchor))


def _main_name(pages: Sequence[tuple[Sequence[str], Sequence[str]]]) -> list[str]:
    """The spellings (names that start alike) of the one long name that most of these pages
    show (each page: the names beside a label, those in its text); none when two names are on
    as many pages, or when it only stands in the text of one: an invoice names its buyer."""
    spellings: list[list[str]] = []
    shown_on: list[set[int]] = []  # per name: the pages that show it
    labelled: set[int] = set()
    for number, (beside, in_text) in enumerate(pages):
        for ck in (*beside, *in_text):
            if len(ck) < SAME_NAME:
                continue
            at = next((i for i, known in enumerate(spellings)
                       if _start_alike([ck], known)), None)
            if at is None:
                at = len(spellings)
                spellings.append([])
                shown_on.append(set())
            if ck not in spellings[at]:
                spellings[at].append(ck)
            shown_on[at].add(number)
            if ck in beside:
                labelled.add(at)
    counts = [len(its) for its in shown_on]
    top = max(counts, default=0)
    if counts.count(top) != 1:
        return []
    at = counts.index(top)
    return spellings[at] if at in labelled or top >= NAME_PAGES else []


def _join_other_kinds(links: _Links, state: dict[str, _Page], pages: Sequence[PageKeys],
                      found: dict[str, list[tuple[str, int]]]) -> None:
    """Two groups whose keys are of different kinds (one was read with a tax number, the other
    with a registry number) are one firm when the name most of their pages show, beside its
    label or in the text, is the same: the page that shows both keys is missing. Only the main
    name counts, as both may name one bank."""
    shown: dict[int, list[tuple[list[str], list[str]]]] = {}
    for page in pages:
        info = state[page.page_id]
        root = links.find(info.anchor) if info.anchor is not None else None
        if root is not None and links.keys[root]:
            shown.setdefault(root, []).append(
                (list(info.trusted_names.values()), [ck for ck, _node in found[page.page_id]]))
    known: list[tuple[int, list[str]]] = []
    by_head: dict[str, list[int]] = {}  # the start of a main name -> its places in `known`
    for root, names in shown.items():
        main = _main_name(names)
        heads = {ck[:NAME_HEAD] for ck in main}
        for at in sorted({at for head in heads for at in by_head.get(head, ())}):
            other, theirs = known[at]
            a, b = links.find(root), links.find(other)
            if a != b and not links.keys[a].keys() & links.keys[b].keys() and any(
                    _same_name(x, y) for x in main for y in theirs):
                links.join(a, b)
        for head in heads:
            by_head.setdefault(head, []).append(len(known))
        known.append((root, main))


def _look_up_mentions(links: _Links, state: dict[str, _Page], pages: Sequence[PageKeys],
                      equivalents: Sequence[tuple[str, str]]) -> None:
    """A page no trusted value placed goes to the one firm its text names. With names of
    several groups it goes to the only one that has a key; else it stays open.

    Names that start alike and are found in one text are spellings of one name (OCR reads a
    long ünvan a little differently on every page): their groups are joined first, unless one
    has a key."""
    found: dict[str, list[tuple[str, int]]] = {}
    for page in pages:
        keys = [role_key(value, equivalents) for value in page.mentions]
        nodes = [links.lookup(value, ck, 0)
                 for value, ck in zip(page.mentions, keys, strict=True)]
        here = found[page.page_id] = [(ck, node) for ck, node in zip(keys, nodes, strict=True)
                                      if node is not None]
        for i, (a, first) in enumerate(here):
            for b, second in here[i + 1:]:
                ra, rb = links.find(first), links.find(second)
                if ra != rb and not links.keys[ra] and not links.keys[rb] and (
                        _start_alike([a], [b])):
                    links.join(ra, rb)
    # a page with a trusted key that names one firm ties that name to the key
    for page in pages:
        info = state[page.page_id]
        if not info.strong:
            continue
        own = links.find(info.anchor)
        others = list({links.find(node) for _ck, node in found[page.page_id]} - {own})
        if len(others) == 1 and not links.keys[others[0]]:
            links.join(own, others[0])
    _join_other_kinds(links, state, pages, found)
    for page in pages:
        info = state[page.page_id]
        if info.anchor is not None:
            continue
        groups = {links.find(node) for _ck, node in found[page.page_id]}
        if len(groups) > 1:
            groups = {root for root in groups if links.keys[root]}
        if len(groups) == 1:
            info.anchor = groups.pop()
            info.mentioned = True


def _look_up(links: _Links, state: dict[str, _Page],
             loose: dict[str, list[tuple[RoleValue, str]]]) -> None:
    """Untrusted values only look a group up; they never make one, so they never cut. A value
    that fits its rules finds a trusted value within the tolerance, or the same value read
    unsure on a page that is already placed (two pages agree). A value that breaks its rules
    counts only when it is a near miss (NEAR_MISS) of either. Repeated until nothing moves:
    a page placed this way lends its unsure values to the next."""
    near = min(NEAR_MISS, links.tolerance)
    # node space -> {ck: nodes} of placed unsure values, and the same keys to look near
    agreed: dict[str, dict[str, set[int]]] = {}
    agreed_keys: dict[str, NearKeys] = {}

    def lend(pid: str) -> None:
        for value, ck in loose.get(pid, []):
            if not value.fits:
                continue
            space = _space(value)
            nodes = agreed.setdefault(space, {})
            if ck not in nodes:
                nodes[ck] = set()
                agreed_keys.setdefault(space, NearKeys()).add(ck)
            nodes[ck].add(state[pid].anchor)

    def agreeing(value: RoleValue, ck: str) -> set[int]:
        nodes = agreed.get(_space(value), {})
        if value.fits or not nodes:
            return nodes.get(ck, set())
        return {node for known in agreed_keys[_space(value)].near(ck, near)
                for node in nodes[known]}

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
                    groups |= links.near(value, ck, limit)
                    groups.update(links.find(node) for node in agreeing(value, ck))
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
    _join_same_names(links, state, pages, equivalents)
    _look_up_mentions(links, state, pages, equivalents)
    _look_up(links, state, loose)
    keyed = any(links.keys.values())
    numbers: dict[int, int] = {}
    firms: dict[str, int | None] = {}
    name_roots: dict[str, int] = {}
    for page in pages:
        info = state[page.page_id]
        root = links.find(info.anchor) if info.anchor is not None else None
        if root is None or (keyed and not links.keys[root]):
            firms[page.page_id] = None  # a name no key was ever read with: see `place`
            if root is not None and not info.looked_up:
                name_roots[page.page_id] = root
            continue
        firms[page.page_id] = numbers.setdefault(root, len(numbers) + 1)
    name_numbers = {root: len(numbers) + i
                    for i, root in enumerate(dict.fromkeys(name_roots.values()), 1)}
    name_groups = {pid: name_numbers[root] for pid, root in name_roots.items()}
    labels = {}
    for root, number in numbers.items():
        first = min((min(nodes) for nodes in links.keys[root].values()), default=root)
        labels[number] = links.texts[first]
    return FirmLinks(
        firms, frozenset(pid for pid, info in state.items() if info.strong), conflicts,
        {pid: info.names for pid, info in state.items()},
        {pid: info.trusted_names for pid, info in state.items()},
        frozenset(pid for pid, info in state.items() if info.loose_key), labels,
        frozenset(pid for pid, info in state.items() if info.looked_up),
        {pid: info.trusted for pid, info in state.items()},
        frozenset(pid for pid, info in state.items() if info.mentioned), name_groups,
        {number: frozenset(links.keys[root]) for root, number in numbers.items()})


@dataclass(frozen=True)
class Placement:
    firms: tuple[int | None, ...]  # per page of the range: its firm after the rules
    # name-only pages the neighbour rule could not place, and pages whose untrusted lookup
    # named a firm that is not on the page before or after them
    unplaced: frozenset[str]
    # page id -> why staff should look: the first page of a name group placed by a likeness, a
    # page with a key of another kind among one firm's pages
    alike: dict[str, str] = field(default_factory=dict)
    # pages of a name group no rule could tie to a firm, but for its first: they belong together
    together: frozenset[str] = frozenset()


OTHER_KEY = "Sayfada başka bir anahtar var; firmanın sayfaları arasında olduğu için ayrılmadı"
ALIKE = "Ünvan komşu belgedekine benziyor ama aynı okunmadı"
START = 12  # two names that start alike this far are near each other
START_OFF = 2  # characters that may be off in it: a neighbour is only compared, and marked


def _voted(links: FirmLinks, page_ids: Sequence[str]) -> list[str]:
    """The most frequent trusted name of the pages, per name variable."""
    counts: dict[str, Counter[str]] = {}
    for pid in page_ids:
        for var, ck in links.trusted_names.get(pid, {}).items():
            counts.setdefault(var, Counter())[ck] += 1
    return [counter.most_common(1)[0][0] for counter in counts.values()]


def _run_names(links: FirmLinks, page_ids: Sequence[str], firms: list[int | None],
               at: int, step: int) -> list[str]:
    """The voted names of the run of `firms[at]` around `at`, walking by `step` over its pages
    and pages without a firm."""
    firm, pids, i = firms[at], [], at
    while 0 <= i < len(firms) and firms[i] in (firm, None):
        if firms[i] == firm:
            pids.append(page_ids[i])
        i += step
    return _voted(links, pids)


def _gap(names: Sequence[str], voted: Sequence[str]) -> int | None:
    return min((distance(a, b) for a in names for b in voted), default=None)


def _start_alike(names: Sequence[str], voted: Sequence[str]) -> bool:
    return any(min(len(a), len(b)) >= START and distance(a[:START], b[:START]) <= START_OFF
               for a in names for b in voted)


def same_spelling(a: str, b: str) -> bool:
    """Two readings that start alike: one name, spelled a little differently."""
    return _start_alike([a], [b])


def _neighbours(firms: list[int | None], first: int, last: int) -> tuple[int | None, int | None]:
    """The nearest pages with a firm before `first` and after `last`."""
    return (next((i for i in range(first - 1, -1, -1) if firms[i] is not None), None),
            next((i for i in range(last + 1, len(firms)) if firms[i] is not None), None))


def _drop_far_lookups(page_ids: Sequence[str], links: FirmLinks,
                      firms: list[int | None]) -> set[int]:
    """An untrusted reading never starts a document by itself (spec section 5.2): it keeps the
    firm it looked up only when the page before or after it has that firm. A name in the text
    is surer: the nearest page placed by a trusted value, before or after, must have its firm."""
    weak = links.looked_up | links.mentioned
    solid = [firm if pid not in weak else None
             for pid, firm in zip(page_ids, firms, strict=True)]
    dropped = set()
    for k, pid in enumerate(page_ids):
        if firms[k] is None or pid not in weak:
            continue
        if pid in links.mentioned:
            near = _neighbours(solid, k, k)
        else:
            near = tuple(i for i in (k - 1, k + 1) if 0 <= i < len(firms))
        if firms[k] not in {solid[i] for i in near if i is not None}:
            dropped.add(k)
    for k in dropped:
        firms[k] = None
    return dropped


def _pages_of(firms: Sequence[int | None]) -> dict[int, list[int]]:
    """Firm -> the indices of its pages, in order."""
    pages: dict[int, list[int]] = {}
    for k, firm in enumerate(firms):
        if firm is not None:
            pages.setdefault(firm, []).append(k)
    return pages


def _join_lone_keys(page_ids: Sequence[str], links: FirmLinks,
                    firms: list[int | None]) -> dict[str, str]:
    """A key that nothing ties to the firm whose pages lie on both sides of it, and of a kind
    that firm was never read with, does not make a firm: the tax number of the bank on a
    payment slip, or the firm's own that no other page shows. Only pages placed by trusted
    values tell where a firm lies. Returns the pages to look at."""
    weak = links.looked_up | links.mentioned
    spans = _pages_of([None if pid in weak else firm
                       for pid, firm in zip(page_ids, firms, strict=True)])
    look = {}
    open_: list[int] = []  # firms that began before this one and are not over yet
    for firm, at in spans.items():  # in the order they begin
        open_ = [other for other in open_ if spans[other][-1] > at[0]]
        around = [other for other in open_ if at[-1] < spans[other][-1]]
        open_.append(firm)
        if len(around) != 1:
            continue
        kinds = links.key_variables.get(firm, frozenset())
        others = links.key_variables.get(around[0], frozenset())
        if not kinds or not others or kinds & others:
            continue
        for k, its_firm in enumerate(firms):
            if its_firm == firm:
                firms[k] = around[0]
        look.update({page_ids[k]: OTHER_KEY for k in at if page_ids[k] in links.strong})
    return look


def _join_name_groups(page_ids: Sequence[str], links: FirmLinks,
                      firms: list[int | None]) -> dict[int, list[int]]:
    """A firm's pages are one unbroken run, so a name group whose pages lie among those of one
    firm, and of no other, is that firm under another name (an old ünvan, a misread one).
    Returns the groups left over: number -> page indices."""
    groups: dict[int, list[int]] = {}
    for k, pid in enumerate(page_ids):
        if firms[k] is None and pid in links.name_groups:
            groups.setdefault(links.name_groups[pid], []).append(k)
    spans = _pages_of(firms)
    for number, pages in list(groups.items()):
        around = {firm for firm, at in spans.items() if at[0] < pages[-1] and pages[0] < at[-1]}
        if len(around) == 1:
            firm = around.pop()
            for k in groups.pop(number):
                firms[k] = firm
    return groups


def _name_firms(page_ids: Sequence[str], links: FirmLinks, groups: dict[int, list[int]],
                firms: Sequence[int | None]) -> dict[int, list[int]]:
    """The name groups that are firms of their own though no key was read with them: a long
    name, read beside its label, on NAME_PAGES pages or more, with no other firm's page among
    them. (A name on one page may be the other party of a contract.) As a firm's pages are one
    unbroken run, a group whose pages lie among a larger one's is that firm under another
    name; one that reaches into several is nobody's."""
    found: dict[int, list[int]] = {}
    for number, pages in sorted(groups.items(), key=lambda item: -len(item[1])):
        names = [ck for k in pages for ck in links.trusted_names.get(page_ids[k], {}).values()]
        host = next((other for other, its in found.items()
                     if its[0] <= pages[0] and pages[-1] <= its[-1]), None)
        if host is not None:
            found[host] = sorted(found[host] + pages)
        elif (len(pages) >= NAME_PAGES and any(len(ck) >= SAME_NAME for ck in names)
              and all(firm is None for firm in firms[pages[0]:pages[-1] + 1])
              and not any(its[0] < pages[-1] and pages[0] < its[-1] for its in found.values())):
            found[number] = pages
    # two spellings of one name, one after the other
    last: int | None = None
    for number in sorted(found, key=lambda n: found[n][0]):
        if last is not None and _start_alike(
                _voted(links, [page_ids[k] for k in found[last]]),
                _voted(links, [page_ids[k] for k in found[number]])):
            found[last] = found[last] + found.pop(number)
        else:
            last = number
    return found


def _sandwich(page_ids: Sequence[str], links: FirmLinks, firms: list[int | None],
              named: frozenset[str] = frozenset()) -> None:
    """Between two pages of firm X, every page belongs to X unless a trusted key of another
    firm stands between them, or one of the pages `named` that make a firm by its name."""
    open_: dict[int, int] = {}  # firm -> its last page index not closed by another firm's key
    for j, pid in enumerate(page_ids):
        firm = firms[j]
        if firm is None:
            continue
        if pid in links.strong or pid in named:
            open_ = {f: i for f, i in open_.items() if f == firm}
        i = open_.get(firm)
        if i is not None and j - i > 1:
            for k in range(i + 1, j):
                firms[k] = firm
            open_ = {f: last for f, last in open_.items() if f == firm or last < i}
        open_[firm] = j


def place(page_ids: Sequence[str], links: FirmLinks, tolerance: int) -> Placement:
    """The firm of each page of one unbroken stretch, in creation order: the sandwich rule
    (`_sandwich`), name groups among one firm's pages (`_join_name_groups`), and the neighbour
    rule: a name-only page or name group with no firm joins the run before or after it whose
    voted names are within the tolerance, else start alike, when only one is."""
    firms = [links.firm_of(pid) for pid in page_ids]
    alike = _join_lone_keys(page_ids, links, firms)
    dropped = _drop_far_lookups(page_ids, links, firms)
    groups = _join_name_groups(page_ids, links, firms)
    alike.update(_join_lone_keys(page_ids, links, firms))  # a name group may widen a firm
    _sandwich(page_ids, links, firms)
    unplaced = {page_ids[k] for k in dropped if firms[k] is None}

    def neighbour(names: Sequence[str], first: int, last: int) -> tuple[int | None, bool]:
        """(the firm of the one run near these names, whether they only start alike)"""
        sides = [(firms[at], _run_names(links, page_ids, firms, at, step))
                 for at, step in zip(_neighbours(firms, first, last), (-1, 1), strict=True)
                 if at is not None]
        near = [firm for firm, voted in sides
                if (gap := _gap(names, voted)) is not None and gap <= tolerance]
        if near:
            return (near[0] if len(near) == 1 else None), False
        near = [firm for firm, voted in sides if _start_alike(names, voted)]
        return (near[0] if len(near) == 1 else None), True

    together: set[str] = set()
    left: dict[int, list[int]] = {}  # name groups like no neighbour
    for number, pages in groups.items():
        pages = [k for k in pages if firms[k] is None]
        if len(pages) < 2:
            if pages:
                left[number] = pages
            continue  # one page: the neighbour rule below
        first, last = pages[0], pages[-1]
        if any(firm is not None for firm in firms[first:last + 1]):
            continue  # another firm's pages lie between: each page by itself
        firm, likeness = neighbour(_voted(links, [page_ids[k] for k in pages]), first, last)
        if firm is None:
            left[number] = pages
            continue
        firms[first:last + 1] = [firm] * (last + 1 - first)
        if likeness:
            alike[page_ids[first]] = ALIKE
    named: set[str] = set()
    for number, pages in _name_firms(page_ids, links, left, firms).items():
        for k in pages:
            firms[k] = number
        named.update(page_ids[k] for k in pages if links.trusted_names.get(page_ids[k]))
    for pages in left.values():
        if len(pages) > 1 and firms[pages[0]] is None:
            together.update(page_ids[pages[0] + 1:pages[-1] + 1])
    for k, pid in enumerate(page_ids):
        names = list(links.names.get(pid, {}).values())
        if firms[k] is not None or not names or k in dropped or pid in together:
            continue
        firm, likeness = neighbour(names, k, k)
        if firm is None:
            unplaced.add(pid)
            continue
        firms[k] = firm
        if likeness:
            alike[pid] = ALIKE
    _sandwich(page_ids, links, firms, frozenset(named))
    return Placement(tuple(firms),
                     frozenset(pid for k, pid in enumerate(page_ids)
                               if pid in unplaced and firms[k] is None and pid not in together),
                     alike, frozenset(together))
