"""Content-based grouping: read one value set per page, cut where the keys change, then vote.

Pure data work: `read_pages` is the only part that touches images (through the callbacks it is
given); `propose_groups` and `vote` work on `Job.page_values` alone.
"""

from __future__ import annotations

import dataclasses
import unicodedata
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from statistics import mean

import pypdfium2 as pdfium
from PIL import Image

from evrakci.pipeline.cuts import Document, compute_documents, cut_kinds
from evrakci.pipeline.job import GroupMark, Job
from evrakci.pipeline.ocr.engine import EngineUnavailable, OcrEngine
from evrakci.pipeline.ocr.metrics import edit_ops
from evrakci.pipeline.templates.model import Template, template_revision, turkish_upper
from evrakci.pipeline.templates.read import read_document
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
    "vote",
]


def compare_key(text: str, equivalents: Sequence[tuple[str, str]]) -> str:
    """What two readings are compared by: NFC, Turkish upper case, equivalents applied
    (longest find first), then only letters and digits."""
    upper = turkish_upper(unicodedata.normalize("NFC", text))
    for find, replace in sorted(equivalents, key=lambda pair: -len(pair[0])):
        upper = upper.replace(turkish_upper(find), turkish_upper(replace))
    return "".join(c for c in upper if c.isalnum())


def distance(a: str, b: str) -> int:
    return sum(1 for kind, _, _ in edit_ops(a, b) if kind != "eq")


@dataclass(frozen=True)
class ReadResult:
    read: int  # pages read now
    failed: dict[str, str]  # page id -> why it could not be read (it is retried by the next run)


def _unreadable(template: Template, problem: str) -> dict[str, VariableValue]:
    """The values of a page that could not be read: every variable flagged and empty, with the
    problem on a reading where the variable has a box to read."""
    return {v.key: VariableValue("", 0.0, None, True, "", (
        (SectionReading(0, "", 0.0, problem),) if v.sections else ()))
            for v in template.variables}


def read_pages(
    job: Job,
    template: Template,
    page_ids: Sequence[str],
    page_image: Callable[[str], Image.Image],
    engine: OcrEngine,
    progress: Callable[[int, int], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> ReadResult:
    """Read each page as a one-page document into `job.page_values`. Pages already read with
    this template and revision are skipped, so a stopped run resumes. A page that cannot be
    read (its file, the PDF or the engine fails) is stored as unreadable without a source, so
    the next run tries it again; the run goes on. Whether the engine is there at all is the
    caller's check (`engine.available()`), made once before."""
    source = (template.id, template_revision(template))
    total, read = len(page_ids), 0
    failed: dict[str, str] = {}
    for number, pid in enumerate(page_ids, 1):
        if should_stop is not None and should_stop():
            break
        if job.page_value_sources.get(pid) != source:
            try:
                image = page_image(pid)
                values = read_document(template, 1, lambda _, image=image: image, engine)
            except (OSError, pdfium.PdfiumError, EngineUnavailable, RuntimeError) as error:
                failed[pid] = f"Sayfa okunamadı: {error}"
                job.page_values[pid] = _unreadable(template, failed[pid])
                job.page_value_sources.pop(pid, None)
            else:
                job.page_values[pid] = values
                job.page_value_sources[pid] = source
                read += 1
        if progress is not None:
            progress(number, total)
    return ReadResult(read, failed)


def failed_text(job: Job, failed: Mapping[str, str]) -> str:
    """"2 sayfa okunamadı: sayfa 3, 7" (positions in the job); "" when nothing failed."""
    if not failed:
        return ""
    positions = sorted(job.position_of(pid) for pid in failed)
    return f"{len(failed)} sayfa okunamadı: sayfa {', '.join(map(str, positions))}"


@dataclass(frozen=True)
class Group:
    page_ids: tuple[str, ...]
    start: str  # what started it: an existing cut kind, "degisti" / "karisik", or "aralik"
    marks: Mapping[str, GroupMark]


_VALUE_CUTS = ("degisti", "karisik")
RANGE_EDGE_DETAIL = "Aralık burada başlıyor"  # the detail of an "aralik" mark


class _Run:
    """A group being built: its pages and the comparison keys seen so far per key variable."""

    def __init__(self, start: str) -> None:
        self.start = start
        self.pids: list[str] = []
        self.counts: dict[str, Counter[str]] = {}
        self.raw: dict[tuple[str, str], str] = {}  # first raw text seen for a comparison key

    def add(self, pid: str, keys: Mapping[str, tuple[str, str]]) -> None:
        self.pids.append(pid)
        for var, (ck, raw) in keys.items():
            self.counts.setdefault(var, Counter())[ck] += 1
            self.raw.setdefault((var, ck), raw)

    def leading(self, var: str) -> str | None:
        counter = self.counts.get(var)
        return counter.most_common(1)[0][0] if counter else None  # first seen wins a tie

    def leaders(self) -> dict[str, str]:
        return {var: lead for var in self.counts if (lead := self.leading(var)) is not None}

    def absorb(self, other: _Run) -> None:
        self.pids += other.pids
        for var, counter in other.counts.items():
            self.counts.setdefault(var, Counter()).update(counter)
        for key, raw in other.raw.items():
            self.raw.setdefault(key, raw)


def _page_keys(job: Job, template: Template, pid: str) -> dict[str, tuple[str, str]]:
    """The readable key values of a page as {variable key: (comparison key, raw text)}."""
    values = job.page_values.get(pid, {})
    keys = {}
    for variable in template.group_keys():
        value = values.get(variable.key)
        if value is None or value.flagged or not value.value:
            continue
        ck = compare_key(value.value, template.equivalents)
        if ck:
            keys[variable.key] = (ck, value.value)
    return keys


def _segments(job: Job, page_ids: Sequence[str]) -> list[tuple[str, list[str]]]:
    """Pages of the range cut at the existing documents: [(what started it, page ids)]. A range
    that begins inside a document starts with "aralik" (the range edge)."""
    wanted = set(page_ids)
    # Marks made by an earlier grouping are replaced, so they are not boundaries; staff's are.
    staff = {pid: mark for pid, mark in job.group_marks.items()
             if mark.reason in ("elle", "kaldirildi")}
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


def _walk(job: Job, template: Template, start: str, pages: list[str],
          marks: dict[str, GroupMark]) -> list[_Run]:
    names = {v.key: v.name for v in template.group_keys()}
    runs = [_Run(start)]
    removed = {pid for pid, mark in job.group_marks.items() if mark.reason == "kaldirildi"}
    if start == "aralik":
        marks[pages[0]] = GroupMark("aralik", RANGE_EDGE_DETAIL, True)
    for pid in pages:
        keys = _page_keys(job, template, pid)
        run = runs[-1]
        equal, within, beyond = [], [], []
        for var, (ck, _) in keys.items():
            lead = run.leading(var)
            if lead is None:
                continue
            gap = distance(lead, ck)
            bucket = equal if gap == 0 else within if gap <= template.group_tolerance else beyond
            bucket.append(var)
        if not keys:
            if pid != pages[0]:
                marks[pid] = GroupMark("okunamadi", "", False)
        elif beyond or within:
            detail = "; ".join(
                f"{names[var]}: {run.raw[(var, run.leading(var))]} / {keys[var][1]}"
                for var in beyond + within
            )
            if beyond and pid not in removed:
                reason = "karisik" if equal else "degisti"
                marks[pid] = GroupMark(reason, detail, True)
                run = _Run(reason)
                runs.append(run)
            else:
                marks[pid] = GroupMark("benzer", detail, False)
        if pid in removed and not (start == "aralik" and pid == pages[0]):
            marks[pid] = job.group_marks[pid]  # staff said "same document here": it stays
        run.add(pid, keys)
    return _fold_single_pages(runs, marks)


def _fold_single_pages(runs: list[_Run], marks: dict[str, GroupMark]) -> list[_Run]:
    """A one-page group between two value cuts whose neighbours agree is one misread page."""
    i = 1
    while i < len(runs) - 1:
        before, middle, after = runs[i - 1], runs[i], runs[i + 1]
        if (len(middle.pids) == 1 and middle.start in _VALUE_CUTS and after.start in _VALUE_CUTS
                and before.leaders() and before.leaders() == after.leaders()):
            pid = middle.pids[0]
            marks[pid] = GroupMark("tek_sayfa", marks[pid].detail, False)
            marks.pop(after.pids[0], None)
            before.absorb(middle)
            before.absorb(after)
            del runs[i:i + 2]
        else:
            i += 1
    return runs


def propose_groups(job: Job, template: Template, page_ids: Sequence[str]) -> list[Group]:
    """Group the pages by their key values (spec section 5). Existing document starts inside
    the range are hard boundaries; nothing is read here (see `read_pages`)."""
    groups = []
    for start, pages in _segments(job, page_ids):
        marks: dict[str, GroupMark] = {}
        for run in _walk(job, template, start, pages, marks):
            groups.append(Group(tuple(run.pids), run.start,
                                {pid: marks[pid] for pid in run.pids if pid in marks}))
    return groups


@dataclass(frozen=True)
class Vote:
    value: VariableValue
    support: int  # pages that agree with the winner
    of: int  # pages with any text for the variable


def _best(readings: list[SectionReading]) -> SectionReading:
    return max(readings, key=lambda r: r.confidence)


def _vote_variable(template: Template, values: list[VariableValue],
                   strip: bool = False) -> Vote | None:
    texts: dict[str, list[SectionReading]] = {}  # comparison key -> unflagged readings
    flagged: list[SectionReading] = []
    of = 0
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
        elif value.value:
            of += 1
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
    ranked = sorted(texts.items(), key=lambda item: -len(item[1]))
    candidates = tuple(SectionReading(r.section, r.text, _best(rs).confidence)
                       for r, rs in ((shown(rs), rs) for _, rs in ranked))
    top, support = ranked[0][1], len(ranked[0][1])
    if len(ranked) > 1 and len(ranked[1][1]) == support:
        tied = (shown(rs) for _, rs in ranked if len(rs) == support)
        best = max(tied, key=lambda r: r.confidence)
        return Vote(VariableValue("", 0.0, None, True, best.text, candidates), support, of)
    winner = shown(top)
    section = winner.section if winner.section >= 0 else None
    return Vote(VariableValue(winner.text, mean(r.confidence for r in top), section, False, "",
                              candidates), support, of)


def vote(template: Template, page_values: Sequence[Mapping[str, VariableValue]]) -> dict[str, Vote]:
    """One value per variable for a group of pages (spec section 6). Variables no page has any
    text for are left out."""
    result = {}
    for variable in template.variables:
        values = [pv[variable.key] for pv in page_values if variable.key in pv]
        outcome = _vote_variable(template, values, variable.strip_suffixes)
        if outcome is not None:
            result[variable.key] = outcome
    return result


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
