"""Content-based grouping: read one value set per page, cut where the firm changes, then vote.

Pure data work: `read_pages` is the only part that touches images (through the callbacks it is
given); `propose_groups` and `vote` work on `Job.page_values` alone.
"""

from __future__ import annotations

import dataclasses
import threading
from collections import Counter
from collections.abc import Callable, Hashable, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor, wait
from contextlib import closing
from dataclasses import dataclass
from functools import partial
from statistics import mean

import pypdfium2 as pdfium
from PIL import Image

from evrakci.pipeline.cuts import Document, compute_documents, cut_kinds
from evrakci.pipeline.fastsplit import (
    DIFFERENT,
    SAME,
    UNKNOWN,
    SplitOptions,
    bisect_runs,
    split_runs,
)
from evrakci.pipeline.firms import (
    PageKeys,
    Placement,
    RoleValue,
    key_limit,
    link_firms,
    place,
    role_key,
    same_spelling,
)
from evrakci.pipeline.job import STAFF_REASONS, GroupMark, Job, parse_page_id
from evrakci.pipeline.journal import ReadJournal
from evrakci.pipeline.mentions import (
    MENTIONS,
    find_names,
    has_legal_form,
    mention_value,
    mentioned_names,
    name_end,
    page_text_key,
)
from evrakci.pipeline.ocr.engine import EngineUnavailable, OcrEngine
from evrakci.pipeline.readers import ask_for_full_speed, in_order
from evrakci.pipeline.templates.keys import compare_key, distance
from evrakci.pipeline.templates.model import Template, template_revision
from evrakci.pipeline.templates.read import REPEATED, read_document
from evrakci.pipeline.templates.shapes import judge_value, matches, shape_problem
from evrakci.pipeline.templates.values import SectionReading, VariableValue, strip_suffix

__all__ = [
    "RANGE_EDGE_DETAIL",
    "Group",
    "ReadResult",
    "Vote",
    "VoteLine",
    "compare_key",
    "distance",
    "document_vote",
    "failed_text",
    "propose_groups",
    "read_pages",
    "read_runs",
    "vote",
    "voted_values",
]


@dataclass(frozen=True)
class ReadResult:
    read: int  # pages read now
    failed: dict[str, str]  # page id -> why it could not be read (it is retried by the next run)
    skipped: frozenset[str] = frozenset()  # left unread by the fast split (inside one run)


def _unreadable(template: Template, problem: str) -> dict[str, VariableValue]:
    """The values of a page that could not be read: every variable flagged and empty, with the
    problem on a reading where the variable has a box to read."""
    return {v.key: VariableValue("", 0.0, None, True, "", (
        (SectionReading(0, "", 0.0, problem),) if v.sections else ()))
            for v in template.variables}


def note_mentions(job: Job, template: Template, page_ids: Sequence[str],
                   texts: Mapping[str, str]) -> None:
    """Look for the trusted firm names of the pages in the text of the pages read now (the text
    is not kept, so a later run does not search these pages again)."""
    known: dict[str, str] = {}
    for pid in page_ids if texts else ():
        for value in _role_values(job, template, pid):
            if value.name and not value.flagged and value.confidence >= template.min_confidence:
                known.setdefault(compare_key(value.text, template.equivalents), value.text)
    # in page order, however the readings came in
    ordered = {pid: texts[pid] for pid in page_ids if pid in texts}
    for pid, names in find_names(ordered, known).items():
        job.page_values[pid] = {**job.page_values[pid], MENTIONS: mention_value(names)}


# a page's values and the key of its text (None: no firm names to look for, or no text read)
PageReading = tuple[dict[str, VariableValue], str | None]


def _read_page(template: Template, pid: str, page_image: Callable[[str], Image.Image],
               engine: OcrEngine, lists) -> PageReading:
    image = page_image(pid)
    text = None

    def keep(_index: int, lines) -> None:
        nonlocal text
        text = page_text_key(lines, template.equivalents)

    names = any(v.firm_name for v in template.variables)
    values = read_document(template, 1, lambda _: image, engine, lists,
                           on_lines=keep if names else None)
    return values, text


def read_pages(
    job: Job,
    template: Template,
    page_ids: Sequence[str],
    page_image: Callable[[str], Image.Image],
    engine: OcrEngine,
    progress: Callable[[int, int], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
    lists=None,
    texts: dict[str, str] | None = None,
    reading: Callable[[str], PageReading] | None = None,
    workers: int = 1,
    journal: ReadJournal | None = None,
) -> ReadResult:
    """Read each page as a one-page document into `job.page_values`. Pages already read with
    this template and revision are skipped, so a stopped run resumes. A page that cannot be
    read (its file, the PDF or the engine fails) is stored as unreadable without a source, so
    the next run tries it again; the run goes on. At the end the firm names read for certain
    are looked for in the text of the pages read now; with `texts` given, the text keys of those
    pages go there instead and the caller does that. `reading` gives a page's reading when the
    caller has its own way to it. `workers` pages are read at once, and stored in their order
    by the calling thread; `journal` keeps each one as it is stored. Whether the engine is there
    at all is the caller's check (`engine.available()`), made once before."""
    source = (template.id, template_revision(template, lists))
    total, read = len(page_ids), 0
    failed: dict[str, str] = {}
    found = {} if texts is None else texts
    if reading is None:
        rendering = threading.Lock()  # pages are rendered one at a time (PDFium)

        def render(pid: str) -> Image.Image:
            with rendering:
                return page_image(pid)

        def reading(pid: str) -> PageReading:
            return _read_page(template, pid, render, engine, lists)

    def attempt(pid: str) -> PageReading | Exception | None:
        """The page's reading, why it failed, or None when the job already has it."""
        if job.page_value_sources.get(pid) == source:
            return None
        try:
            return reading(pid)
        except (OSError, pdfium.PdfiumError, EngineUnavailable, RuntimeError) as error:
            return error

    # closed at once when `progress` raises (a cancel), so no reader is left running
    with closing(in_order(page_ids, attempt, workers, should_stop)) as outcomes:
        for number, (pid, outcome) in enumerate(zip(page_ids, outcomes, strict=False), 1):
            if isinstance(outcome, Exception):
                failed[pid] = f"Sayfa okunamadı: {outcome}"
                job.page_values[pid] = _unreadable(template, failed[pid])
                job.page_value_sources.pop(pid, None)
            elif outcome is not None:
                values, text = outcome
                job.page_values[pid] = values
                job.page_value_sources[pid] = source
                if text is not None:
                    found[pid] = text
                if journal is not None:
                    journal.add(pid, source, values, text)
                read += 1
            if progress is not None:
                progress(number, total)
    if texts is None:
        note_mentions(job, template, page_ids, found)
    return ReadResult(read, failed)


class _Stopped(Exception):
    pass


def _run_key(job: Job, template: Template, pid: str) -> tuple[tuple[str, str], ...] | None:
    """The page's trusted group-key values as (variable, comparison key) pairs, or None when it
    has none: a doubtful key never decides that two pages are one run."""
    keys = {v.key for v in template.group_keys()}
    found = tuple(sorted(
        (value.variable, ck) for value in _role_values(job, template, pid)
        if value.variable in keys and not value.flagged and value.fits
        and value.confidence >= template.min_confidence
        and (ck := role_key(value, template.equivalents))))
    return found or None


def _identity(job: Job, template: Template, pid: str) -> tuple | None:
    """The page's trusted role values (any key or firm name), or None when it has none."""
    found = tuple(sorted(
        (value.variable, ck) for value in _role_values(job, template, pid)
        if not value.flagged and value.fits and value.confidence >= template.min_confidence
        and (ck := role_key(value, template.equivalents))))
    return found or None


class _Relation:
    """Whether two read pages are one firm, for the bisect: the firm linking of the grouping
    (every key and firm name; values read together on one page are one firm) over the pages
    read so far. SAME: linked into one firm, or one firm name in common. DIFFERENT: a key
    variable has a value on each side and the two share none (nor are they within the
    tolerance). UNKNOWN otherwise: nothing links them yet (e.g. a Mersis No on one, only an
    ünvan on the other), so the range is searched on and never cut. Names never make
    DIFFERENT: an old and a new ünvan of one firm are different texts."""

    def __init__(self, job: Job, template: Template, pages: Sequence[str],
                 probed: set[str]) -> None:
        self.job, self.template, self.pages, self.probed = job, template, pages, probed
        self.key_variables = {v.key for v in template.group_keys()}
        self._seen = -1
        self.links = None
        self.firm_keys: dict[int, dict[str, set[str]]] = {}

    def _update(self) -> None:
        if len(self.probed) == self._seen:
            return
        self._seen = len(self.probed)
        t = self.template
        read = [pid for pid in self.pages if pid in self.probed]
        self.links = link_firms([PageKeys(pid, _role_values(self.job, t, pid)) for pid in read],
                                t.group_tolerance, t.equivalents, t.min_confidence)
        self.firm_keys = {}
        for pid in read:
            firm = self.links.firm_of(pid)
            if firm is not None:
                into = self.firm_keys.setdefault(firm, {})
                for var, ck in self._keys(pid).items():
                    into.setdefault(var, set()).add(ck)

    def _keys(self, pid: str) -> dict[str, str]:
        return {var: ck for var, (ck, _text) in self.links.trusted.get(pid, {}).items()
                if var in self.key_variables}

    def __call__(self, a: str, b: str) -> str:
        self._update()
        fa, fb = self.links.firm_of(a), self.links.firm_of(b)
        if fa is not None and fa == fb:
            return SAME
        names_a = set(self.links.trusted_names.get(a, {}).values())
        if names_a & set(self.links.trusted_names.get(b, {}).values()):
            return SAME
        keys_a = (self.firm_keys.get(fa) if fa is not None else None) or {
            var: {ck} for var, ck in self._keys(a).items()}
        keys_b = (self.firm_keys.get(fb) if fb is not None else None) or {
            var: {ck} for var, ck in self._keys(b).items()}
        tolerance = self.template.group_tolerance
        for var in keys_a.keys() & keys_b.keys():
            if not any(distance(x, y) <= key_limit(x, tolerance)
                       for x in keys_a[var] for y in keys_b[var]):
                return DIFFERENT
        return UNKNOWN


def _same_run(_template: Template):
    """Two run keys close a gap only when every shared key is the same comparison key. The
    template's tolerance is left to the grouping: a near key (OCR noise, or another firm with
    a near number) is read around instead, so firm linking sees it as a full read would."""
    def same(a: tuple[tuple[str, str], ...], b: tuple[tuple[str, str], ...]) -> bool:
        left, right = dict(a), dict(b)
        shared = left.keys() & right.keys()
        return bool(shared) and all(left[var] == right[var] for var in shared)
    return same


class _ReadAhead:
    """Pages read at once for the bisect. A round of the search waits for its slowest page;
    meanwhile the free workers read the pages it may ask for next. Such a reading is kept
    here and reaches the job only when the search asks for that page, so what is read into
    the job, and the result, are the same as without it. Several searches (one per stretch of
    pages) may use it at once, each for its own pages."""

    def __init__(self, workers: int, read: Callable[[str], PageReading],
                 should_stop: Callable[[], bool] | None) -> None:
        self._read, self._should_stop = read, should_stop
        self._workers = workers
        ask_for_full_speed()
        self._pool = ThreadPoolExecutor(workers)
        self._ahead: dict[str, Future[PageReading]] = {}
        self._lock = threading.Lock()  # of `_ahead`

    def reading(self, pid: str) -> PageReading:
        """The page's reading: the one made or being made ahead, else read now."""
        with self._lock:
            future = self._ahead.pop(pid, None)
        return self._read(pid) if future is None else future.result()

    def _read_ahead(self, pid: str) -> PageReading:
        if self._should_stop is not None and self._should_stop():
            raise _Stopped
        return self._read(pid)

    def round(self, tasks: Sequence[Callable[[], Hashable]], then: Sequence[str]) -> list:
        """The results of `tasks`, run at once; free workers read the pages `then`."""
        with self._lock:
            for pid, future in list(self._ahead.items()):
                if future.cancel():  # not begun: the round goes first
                    del self._ahead[pid]
            asked = [self._pool.submit(task) for task in tasks]
            for pid in then if self._workers > 1 else ():
                if pid not in self._ahead:
                    self._ahead[pid] = self._pool.submit(self._read_ahead, pid)
        wait(asked)  # when one fails, the others still end before the caller goes on
        return [future.result() for future in asked]

    def close(self) -> None:
        self._pool.shutdown(cancel_futures=True)


def read_runs(
    job: Job,
    template: Template,
    page_ids: Sequence[str],
    page_image: Callable[[str], Image.Image],
    engine: OcrEngine,
    options: SplitOptions | None = None,
    progress: Callable[[int, int], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
    lists=None,
    journal: ReadJournal | None = None,
) -> ReadResult:
    """`read_pages` for "Değere göre böl": with `options.fast` on (and group keys to compare),
    only the pages the fast split needs are read (`pipeline.fastsplit`), searched within each
    stretch between existing hard boundaries; the others are returned as `skipped`. Off, every
    page is read, as `read_pages` does. `progress` gets (pages read, pages in the range).

    With a `journal`, the pages an earlier read of it got to before it was cut off are taken
    from there, and every page read is kept in it; the caller clears it once the job is saved."""
    options = options or SplitOptions(fast=False, workers=1)
    source = (template.id, template_revision(template, lists))
    # of the pages read now, for the names they mention
    texts = journal.restore(job, source, page_ids) if journal is not None else {}
    if not options.fast or not template.group_keys():
        result = read_pages(job, template, page_ids, page_image, engine, progress, should_stop,
                            lists, texts, workers=options.workers, journal=journal)
        note_mentions(job, template, page_ids, texts)
        return result
    total, done = len(page_ids), 0
    read = 0
    failed: dict[str, str] = {}
    probed: set[str] = set()
    same = _same_run(template)
    segments = [pages for _start, pages in _segments(job, page_ids)]
    lock = threading.Lock()  # of the counts and sets above
    rendering = threading.Lock()  # pages are rendered one at a time (PDFium)

    def render(pid: str) -> Image.Image:
        with rendering:
            return page_image(pid)

    def read_page(pid: str) -> PageReading:
        return _read_page(template, pid, render, engine, lists)

    ahead = _ReadAhead(options.workers, read_page, should_stop)

    def run_key(pid: str) -> Hashable:
        """The page's run key, read now (on a worker) if the job has no reading of it."""
        nonlocal done, read
        if should_stop is not None and should_stop():
            raise _Stopped
        result = read_pages(job, template, [pid], render, engine, lists=lists,
                            texts=texts, reading=ahead.reading, journal=journal)
        with lock:
            read += result.read
            failed.update(result.failed)
            probed.add(pid)
            done += 1
            if progress is not None:
                progress(done, total)
            return None if pid in result.failed else _run_key(job, template, pid)

    def identity(pid: str) -> Hashable:
        run_key(pid)  # reads the page
        return _identity(job, template, pid)

    def search(pages: list[str]) -> None:
        """Read what is needed to find the cuts of one stretch of pages."""
        expected: list[str] = []  # what the search may ask for next

        def expect(indices: list[int]) -> None:
            expected[:] = [pages[i] for i in indices
                           if job.page_value_sources.get(pages[i]) != source]

        if options.bisect:
            own: set[str] = set()  # the pages of this stretch read so far
            relation = _Relation(job, template, pages, own)

            def keys_at(indices: list[int]) -> list:
                found = ahead.round([partial(identity, pages[i]) for i in indices], expected)
                own.update(pages[i] for i in indices)
                return found

            bisect_runs(len(pages), keys_at, lookahead=options.lookahead,
                        relation=lambda i, j: relation(pages[i], pages[j]), expect=expect)
            return

        def key_at(i: int) -> Hashable:
            return ahead.round([partial(run_key, pages[i])], expected[:options.workers])[0]

        # a new scanned file is a likely place for a cut (a hint: it never makes one)
        files = [parse_page_id(pid)[0] for pid in pages]
        hints = [1.0 if i and files[i] != files[i - 1] else 0.0 for i in range(len(pages))]
        split_runs(len(pages), key_at, same, options, hints, expect)

    stopped = False
    try:
        # The stretches are searched side by side: each search only waits for its pages, which
        # the readers of `ahead` read, so a job with many cuts keeps them all busy.
        for _ in in_order(segments, search, min(options.workers, len(segments))):
            pass
    except _Stopped:
        stopped = True
    finally:
        ahead.close()
    note_mentions(job, template, page_ids, texts)
    if stopped:
        return ReadResult(read, failed)
    if progress is not None:
        progress(total, total)
    skipped = frozenset(pid for pages in segments for pid in pages
                        if pid not in probed and job.page_value_sources.get(pid) != source)
    return ReadResult(read, failed, skipped)


def failed_text(job: Job, failed: Mapping[str, str]) -> str:
    """"2 sayfa okunamadı: sayfa 3, 7" (positions in the job); "" when nothing failed."""
    if not failed:
        return ""
    positions = sorted(job.position_of(pid) for pid in failed)
    return f"{len(failed)} sayfa okunamadı: sayfa {', '.join(map(str, positions))}"


@dataclass(frozen=True)
class Group:
    page_ids: tuple[str, ...]
    # what started it: an existing cut kind, "degisti" / "karisik" / "tekrar" / "okunamadi",
    # or "aralik"
    start: str
    marks: Mapping[str, GroupMark]
    firm: int | None = None  # the same number for documents of one firm (1: the first seen)


RANGE_EDGE_DETAIL = "Aralık burada başlıyor"  # the detail of an "aralik" mark


def _role_values(job: Job, template: Template, pid: str) -> tuple[RoleValue, ...]:
    """The page's values of the variables with a role (key or firm name). A flagged value
    offers its suggestion or best reading, which may only look a firm up; so does a value
    whose label was found in more than one place."""
    values = job.page_values.get(pid, {})
    found = []
    for variable in template.variables:
        value = values.get(variable.key)
        if value is None or not (variable.group_key or variable.firm_name):
            continue
        value = judge_value(template, variable, value, flag_misfits=False)  # shapes now
        text = value.value
        if value.flagged:
            read = [r for r in value.readings if r.text]
            text = value.suggestion or (max(read, key=lambda r: r.confidence).text
                                        if read else "")
            if not value.suggestion and variable.strip_suffixes:  # readings are raw
                text = strip_suffix(text, template.strip_suffixes)
        # a label found in several places (a gazette page lists many firms) may have been
        # read next to another firm's: its value only looks a firm up, it never links or cuts
        repeated = any(r.section == value.section and r.problem == REPEATED
                       for r in value.readings)
        if text:
            found.append(RoleValue(variable.key, variable.firm_name, text, value.confidence,
                                   value.flagged or repeated, matches(text, variable.shapes),
                                   variable.compare_chars))
    return tuple(found)


def _mentions(job: Job, template: Template, pid: str) -> tuple[RoleValue, ...]:
    """The firm names found in the page's text, as each firm-name variable compares them."""
    found: dict[str, RoleValue] = {}
    for text in mentioned_names(job.page_values.get(pid, {})):
        for variable in template.variables:
            if variable.firm_name:
                value = RoleValue(variable.key, True, text, 0.0, True,
                                  chars=variable.compare_chars)
                found.setdefault(role_key(value, template.equivalents), value)
    return tuple(found.values())


class _Run:
    """A document being built: its firm, pages and the comparison keys seen per variable."""

    def __init__(self, start: str, firm: int | None) -> None:
        self.start = start
        self.firm = firm
        self.pids: list[str] = []
        self.counts: dict[str, Counter[str]] = {}
        self.raw: dict[tuple[str, str], str] = {}  # first raw text seen for a comparison key

    def count(self, keys: Mapping[str, tuple[str, str]]) -> None:
        for var, (ck, raw) in keys.items():
            self.counts.setdefault(var, Counter())[ck] += 1
            self.raw.setdefault((var, ck), raw)

    def leading(self, var: str) -> str | None:
        counter = self.counts.get(var)
        return counter.most_common(1)[0][0] if counter else None  # first seen wins a tie

    def differences(self, values: Mapping[str, tuple[str, str]],
                    names: Mapping[str, str]) -> str:
        """"Name: leading / read" for each variable whose value is not the run's leading one."""
        parts = []
        for var, (ck, raw) in values.items():
            lead = self.leading(var)
            if lead is not None and lead != ck:
                parts.append(f"{names[var]}: {self.raw[(var, lead)]} / {raw}")
        return "; ".join(parts)


def _segments(job: Job, page_ids: Sequence[str]) -> list[tuple[str, list[str]]]:
    """Pages of the range cut at the existing documents: [(what started it, page ids)]. A range
    that begins inside a document starts with "aralik" (the range edge)."""
    wanted = set(page_ids)
    # Marks made by an earlier grouping are replaced, so they are not boundaries; staff's are.
    staff = {pid: mark for pid, mark in job.group_marks.items()
             if mark.reason in STAFF_REASONS}
    job = dataclasses.replace(job, group_marks=staff)
    kinds = cut_kinds(job)
    segments = []
    for document in compute_documents(job):
        pages = [pid for pid in document.page_ids if pid in wanted]
        if pages:
            kind = kinds.get(pages[0], "start")
            if pages[0] != document.page_ids[0]:
                kind = "aralik"
            elif kind == "deger":
                kind = "elle"  # only staff's marks are left, so a value start is staff's cut
            segments.append((kind, pages))
    return segments


class _Grouping:
    """Cuts one range into documents by firm (spec 2026-12-17 section 13.1)."""

    def __init__(self, job: Job, template: Template, segments,
                 skipped: frozenset[str] = frozenset()) -> None:
        self.job, self.template = job, template
        self.skipped = skipped
        pids = [pid for _, pages in segments for pid in pages]
        self.links = link_firms([PageKeys(pid) if pid in skipped
                                 else PageKeys(pid, _role_values(job, template, pid),
                                               _mentions(job, template, pid))
                                 for pid in pids],
                                template.group_tolerance, template.equivalents,
                                template.min_confidence)
        self.trusted = self.links.trusted
        self.names = {v.key: v.name for v in template.variables}
        self.key_vars = {v.key for v in template.group_keys()}
        self.removed = {pid for pid, mark in job.group_marks.items()
                        if mark.reason == "kaldirildi"
                        or (mark.reason == "onaylandi" and not mark.cut)}
        self.seen: dict[int, list[str]] = {}  # firm -> first pages of its documents so far

    def keys(self, pid: str) -> dict[str, tuple[str, str]]:
        return {var: kv for var, kv in self.trusted[pid].items() if var in self.key_vars}

    def segment(self, start: str, pages: list[str]) -> list[tuple[_Run, dict[str, GroupMark]]]:
        placement = place(pages, self.links, self.template.group_tolerance)
        firm_of = dict(zip(pages, placement.firms, strict=True))
        runs = [_Run(start, None)]
        for pid in pages:
            firm, run = firm_of[pid], runs[-1]
            if run.firm is None:
                run.firm = firm
            elif firm not in (None, run.firm) and pid not in self.removed:
                runs.append(_Run("", firm))  # (on a "kaldirildi" page staff said: no cut)
            runs[-1].pids.append(pid)
        marks: dict[str, GroupMark] = {}
        if start == "aralik":
            marks[pages[0]] = GroupMark("aralik", RANGE_EDGE_DETAIL, True)
        for i, run in enumerate(runs):
            if i:
                run.start = self._cut(runs, i, firm_of, marks)
            self._page_marks(run, pages[0], placement, firm_of, marks)
            if run.firm is not None:
                self.seen.setdefault(run.firm, []).append(run.pids[0])
        for pid in pages:
            if pid in self.removed and not (start == "aralik" and pid == pages[0]):
                marks[pid] = self.job.group_marks[pid]  # staff's "no cut here" stays
        return [(run, marks) for run in runs]

    def _intrusion(self, runs: list[_Run], i: int, firm_of: Mapping[str, int | None]) -> bool:
        """Run i is one page with a trusted key of another firm between two runs of one firm."""
        if not 0 < i < len(runs) - 1 or runs[i - 1].firm != runs[i + 1].firm:
            return False
        own = [pid for pid in runs[i].pids if firm_of[pid] == runs[i].firm]
        return len(own) == 1 and own[0] in self.links.strong

    def _cut(self, runs: list[_Run], i: int, firm_of: Mapping[str, int | None],
             marks: dict[str, GroupMark]) -> str:
        """Why run i starts (a value cut): its mark goes on its first page."""
        run, before = runs[i], runs[i - 1]
        pid = run.pids[0]
        for j in (i, i - 1):
            if self._intrusion(runs, j, firm_of):
                outer, inner = runs[j - 1].firm, runs[j].firm
                detail = (f"{self.links.labels[outer]} firmasının sayfaları arasında "
                          f"{self.links.labels[inner]} firmasının anahtarı var")
                marks[pid] = GroupMark("karisik", detail, True)
                return "karisik"
        detail = before.differences(self.trusted[pid], self.names)
        if pid in self.links.conflicts:
            reason = "karisik"
            detail = self.links.conflicts[pid] + (f" ({detail})" if detail else "")
        elif pid in self.links.loose_keys:
            reason = "okunamadi"
        elif run.firm in self.seen:
            reason = "tekrar"
            positions = sorted(self.job.position_of(p) for p in self.seen[run.firm])
            detail = f"Bu firma daha önce de geçti: s. {', '.join(map(str, positions))}"
        else:
            reason = "degisti"
        marks[pid] = GroupMark(reason, detail, True)
        return reason

    def _page_marks(self, run: _Run, first: str, placement: Placement,
                    firm_of: Mapping[str, int | None], marks: dict[str, GroupMark]) -> None:
        """The marks of the run's pages that carry no cut mark, and the run's values. A page
        with no usable key is marked only when its firm is a guess: the range rule placed it
        nowhere (it lies after one firm's last key, before the next firm's first). Pages that
        belong together but to no known firm are marked once, on the first."""
        links = self.links
        for pid in run.pids:
            unread = pid in links.loose_keys or not self.trusted[pid]
            if pid in marks:
                pass  # a cut mark
            elif pid in self.skipped:
                pass  # not read by the fast split: it lies inside the run, nothing to say
            elif pid in links.conflicts:
                marks[pid] = GroupMark("karisik", links.conflicts[pid], False)
            elif pid in placement.alike:
                marks[pid] = GroupMark("benzer", placement.alike[pid], False)
            elif pid in placement.together:
                pass  # its name group's first page carries the mark
            elif pid in placement.unplaced or (pid != first and firm_of[pid] is None
                                               and (unread or pid in links.name_groups)):
                marks[pid] = GroupMark("okunamadi", "", False)
            elif benzer := run.differences(self.keys(pid), self.names):
                marks[pid] = GroupMark("benzer", benzer, False)
            run.count(self.trusted[pid])


def propose_groups(job: Job, template: Template, page_ids: Sequence[str],
                   skipped: frozenset[str] = frozenset()) -> list[Group]:
    """Group the pages by firm along the creation order (spec 2026-12-17 section 13.1).
    Existing document starts inside the range are hard boundaries; nothing is read here (see
    `read_pages`). Groups are numbered by firm in order of first appearance. `skipped` pages
    (left unread by the fast split) count as having no values and get no mark."""
    segments = _segments(job, page_ids)
    grouping = _Grouping(job, template, segments, frozenset(skipped))
    built = [item for start, pages in segments for item in grouping.segment(start, pages)]
    numbers: dict[int, int] = {}
    groups = []
    for run, marks in built:
        firm = None if run.firm is None else numbers.setdefault(run.firm, len(numbers) + 1)
        groups.append(Group(tuple(run.pids), run.start,
                            {pid: marks[pid] for pid in run.pids if pid in marks}, firm))
    return groups


@dataclass(frozen=True)
class Vote:
    value: VariableValue
    support: int  # pages that agree with the winner
    of: int  # pages with any text for the variable


def _best(readings: list[SectionReading]) -> SectionReading:
    return max(readings, key=lambda r: r.confidence)


NAME_LETTERS = 20  # a firm name read shorter than this is a word of the text, not the name
NAME_SHARE = 0.7  # the shown spelling is at least this long, of the longest of its name


def _prefix_gap(a: str, b: str) -> float:
    """How far two readings of one name are apart, over the part both have (one may be cut)."""
    common = min(len(a), len(b))
    return distance(a[:common], b[:common]) / common


def _vote_name(texts: Mapping[str, list[SectionReading]]) -> tuple[VariableValue, int] | None:
    """A firm name read on many pages, each time a little differently, cut off by a line end
    or run on into the next field: readings that start alike are one name. The name of most
    pages wins; it is shown in the spelling closest to all its others (an OCR slip is rarely
    made twice), among the long ones that end in a legal form, if any do, cut where the name
    ends. None when no reading is long enough to be a name: the plain vote decides."""
    names: list[list[tuple[str, SectionReading]]] = []
    for readings in texts.values():
        for reading in readings:
            text = name_end(reading.text)
            key = compare_key(text, ())
            if len(key) < NAME_LETTERS:
                continue
            entry = (key, dataclasses.replace(reading, text=text))
            group = next((g for g in names if same_spelling(key, g[0][0])), None)
            if group is None:
                names.append([entry])
            else:
                group.append(entry)
    if not names:
        return None
    names.sort(key=len, reverse=True)
    support = len(names[0])
    if len(names) > 1 and len(names[1]) == support:
        best = max((r for g in names if len(g) == support for _, r in g),
                   key=lambda r: r.confidence)
        return VariableValue("", 0.0, None, True, best.text, ()), support
    group = names[0]
    formed = [item for item in group if has_legal_form(item[1].text)] or group
    longest = max(len(key) for key, _ in formed)
    shown = min((item for item in formed if len(item[0]) >= NAME_SHARE * longest),
                key=lambda item: (sum(_prefix_gap(item[0], other) for other, _ in group),
                                  -item[1].confidence))[1]
    section = shown.section if shown.section >= 0 else None
    return VariableValue(shown.text, mean(r.confidence for _, r in group), section, False, "",
                         tuple(r for _, r in group)), support


def _vote_variable(template: Template, values: list[VariableValue],
                   strip: bool = False, shapes: Sequence[str] = (),
                   name: bool = False) -> Vote | None:
    texts: dict[str, list[SectionReading]] = {}  # comparison key -> unflagged readings
    flagged: list[SectionReading] = []
    unsure: Counter[str] = Counter()  # comparison key -> flagged readings of it
    of = 0
    # Readings that fit no shape do not count when one does (spec 2026-12-17 section 5.2).
    fitting = any(not v.flagged and v.value and matches(v.value, shapes) for v in values)
    misfit = bool(shapes) and not fitting  # none fits: the vote runs as before, flagged
    for value in values:
        if value.flagged:
            read = [r for r in value.readings if r.text] or (
                [SectionReading(0, value.suggestion, 0.0)] if value.suggestion else [])
            if read:
                of += 1
                best = _best(read)
                if strip:  # flagged readings are raw; stored values are already cleaned
                    best = dataclasses.replace(
                        best, text=strip_suffix(best.text, template.strip_suffixes))
                flagged.append(best)
                unsure[compare_key(best.text, template.equivalents)] += 1
        elif value.value:
            of += 1
            if fitting and not matches(value.value, shapes):
                continue
            reading = SectionReading(
                -1 if value.section is None else value.section, value.value, value.confidence)
            ck = compare_key(value.value, template.equivalents)
            if ck:
                texts.setdefault(ck, []).append(reading)
            else:  # nothing left to compare (only a label): like a flagged reading
                flagged.append(reading)
    if not of:
        return None

    def shown(readings: list[SectionReading]) -> SectionReading:
        # the most frequent spelling, the most confident one on a tie
        spelling = Counter(r.text for r in readings)
        return max((r for r in readings), key=lambda r: (spelling[r.text], r.confidence))

    if not texts:
        best = _best(flagged)
        return Vote(VariableValue("", 0.0, None, True, best.text, (best,)), 0, of)
    if name:
        named = _vote_name(texts)
        if named is not None:
            return Vote(named[0], named[1], of)

    def count(item: tuple[str, list[SectionReading]]) -> int:
        # an unsure reading of the same text backs a sure one (never wins by itself)
        return len(item[1]) + unsure[item[0]]

    ranked = sorted(texts.items(), key=lambda item: -count(item))
    candidates = tuple(SectionReading(r.section, r.text, _best(rs).confidence)
                       for r, rs in ((shown(rs), rs) for _, rs in ranked))
    top, support = ranked[0][1], count(ranked[0])
    if len(ranked) > 1 and count(ranked[1]) == support:
        tied = (shown(item[1]) for item in ranked if count(item) == support)
        best = max(tied, key=lambda r: r.confidence)
        return Vote(VariableValue("", 0.0, None, True, best.text, candidates), support, of)
    winner = shown(top)
    if misfit:  # the problem lets `judge_value` trust the winner once a shape fits it
        candidates = tuple(dataclasses.replace(c, problem=shape_problem(shapes))
                           for c in candidates)
        return Vote(VariableValue("", 0.0, None, True, winner.text, candidates), support, of)
    section = winner.section if winner.section >= 0 else None
    return Vote(VariableValue(winner.text, mean(r.confidence for r in top), section, False, "",
                              candidates), support, of)


def vote(template: Template, page_values: Sequence[Mapping[str, VariableValue]]) -> dict[str, Vote]:
    """One value per variable for a group of pages (spec section 6). Variables no page has any
    text for are left out."""
    result = {}
    for variable in template.variables:
        # judged by the shapes as they are now: shapes are not in the revision (section 5.2)
        values = [judge_value(template, variable, pv[variable.key], flag_misfits=False)
                  for pv in page_values if variable.key in pv]
        outcome = _vote_variable(template, values, variable.strip_suffixes, variable.shapes,
                                 variable.firm_name)
        if outcome is not None:
            result[variable.key] = outcome
    return result


def voted_values(job: Job, template: Template, document: Document,
                 lists=None) -> dict[str, VariableValue] | None:
    """A document whose pages were read one by one (content grouping) with the template as it
    is now: the vote of those pages, one value per variable (nothing read: flagged, empty).
    None when no page of it was: the document is read as a whole (`read_document`), whose
    sections are on its first pages, while a firm's file says its name and numbers anywhere."""
    source = (template.id, template_revision(template, lists))
    pages = [job.page_values[pid] for pid in document.page_ids
             if job.page_value_sources.get(pid) == source and pid in job.page_values]
    if not pages:
        return None
    values = {key: outcome.value for key, outcome in vote(template, pages).items()}
    for variable in template.variables:
        values.setdefault(variable.key, VariableValue("", 0.0, None, True, "", ()))
    return values


@dataclass(frozen=True)
class VoteLine:
    """How one variable of a voted document came about, for the Değerler inspector."""

    support: int  # pages that agree with the shown reading
    of: int  # pages with any text for the variable
    others: tuple[tuple[str, int], ...]  # (other reading, pages that read it), most pages first


def document_vote(job: Job, template: Template, document: Document) -> dict[str, VoteLine] | None:
    """The vote behind a document's values: {variable key: VoteLine}, recomputed from the page
    readings of its pages. None when none of its pages has page readings (the document was not
    made by content grouping)."""
    page_values = [job.page_values[p] for p in document.page_ids if p in job.page_values]
    if not page_values:
        return None
    lines = {}
    for key, outcome in vote(template, page_values).items():
        shown = outcome.value.value or outcome.value.suggestion
        shown_key = compare_key(shown, template.equivalents)
        counts: dict[str, tuple[str, int]] = {}
        for pv in page_values:
            value = pv.get(key)
            if value is None:
                continue
            read = value.value or value.suggestion
            ck = compare_key(read, template.equivalents) if read else ""
            if ck and ck != shown_key:
                counts[ck] = (counts[ck][0], counts[ck][1] + 1) if ck in counts else (read, 1)
        others = tuple(sorted(counts.values(), key=lambda item: -item[1]))
        lines[key] = VoteLine(outcome.support, outcome.of, others)
    return lines
