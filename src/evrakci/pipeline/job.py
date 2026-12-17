"""A job: the scanned batches, what each page is, and every edit the user made.

All edits are methods here, so the command line and the window share them.
Pages are identified by `<batch id>/<index>`, so edits stay on the same pages
when batches are reordered.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace

from evrakci.pipeline.analyze import PageInfo
from evrakci.pipeline.templates.values import SectionReading, VariableValue

JOB_FORMAT_VERSION = 2


def page_id(batch_id: str, index: int) -> str:
    return f"{batch_id}/{index}"


def parse_page_id(pid: str) -> tuple[str, int]:
    batch_id, _, index = pid.rpartition("/")
    return batch_id, int(index)


@dataclass(frozen=True)
class Batch:
    id: str
    file_name: str
    page_count: int


@dataclass(frozen=True)
class FilterApplication:
    page_ids: frozenset[str]
    every_n: int


NO_TEMPLATE = ""  # a template application that takes the template off its pages


@dataclass(frozen=True)
class TemplateApplication:
    template_id: str
    page_ids: frozenset[str]


@dataclass(frozen=True)
class ValueSource:
    """What the stored values were read from: the document's pages and its template."""

    page_ids: tuple[str, ...]
    template_id: str
    revision: str = ""  # template_revision() when read; "" for jobs saved before it existed


# Why a page was marked uncertain by content grouping (GroupMark.reason). "aralik": a plan's
# range began inside a document, so the plan cut there without knowing the pages before it.
# "tekrar": a firm that already had a document earlier in the range starts another one.
# "tek_sayfa" is no longer made (grouping by firm replaced the one-page fold); it stays only so
# that jobs saved before still show their marks as uncertain.
# The other reasons are staff's: "elle" (staff added the cut), "kaldirildi" (staff removed it)
# and "onaylandi" (staff checked a flagged mark and kept it as it is; it keeps the mark's `cut`
# and is never uncertain again).
UNCERTAIN_REASONS = ("karisik", "benzer", "tek_sayfa", "okunamadi", "aralik", "tekrar")
STAFF_REASONS = ("elle", "kaldirildi", "onaylandi")  # a regrouping keeps these marks


@dataclass(frozen=True)
class GroupMark:
    """What content grouping decided about a page: why it is uncertain, and whether it cuts."""

    reason: str
    detail: str = ""
    cut: bool = False


@dataclass(frozen=True)
class LastExport:
    """The last export of the job (additive field: format stays 2, old files read as None)."""

    at: str  # ISO text, local time
    folder: str
    documents: int
    needing_check: int
    state: str = ""  # job_state() when the export was written; "" in files from before it existed


def repeated_files(existing: Iterable[str], new: Iterable[str]) -> list[str]:
    """The names in `new` that are already in `existing` or came earlier in `new` (case does
    not matter, as on Windows). Each repeated name is listed once, in the order met."""
    seen = {name.casefold() for name in existing}
    found: list[str] = []
    for name in new:
        key = name.casefold()
        if key in seen and name not in found:
            found.append(name)
        seen.add(key)
    return found


@dataclass
class Job:
    id: str
    name: str
    batches: list[Batch] = field(default_factory=list)
    pages: dict[str, PageInfo] = field(default_factory=dict)
    drop_empty: bool = False
    deleted: set[str] = field(default_factory=set)
    restored: set[str] = field(default_factory=set)
    rotations: dict[str, int] = field(default_factory=dict)
    manual_cuts: set[str] = field(default_factory=set)
    removed_cuts: set[str] = field(default_factory=set)
    filters: list[FilterApplication] = field(default_factory=list)
    templates: list[TemplateApplication] = field(default_factory=list)
    # Read variable values and reading errors, keyed by each document's first page id.
    values: dict[str, dict[str, VariableValue]] = field(default_factory=dict)
    read_errors: dict[str, str] = field(default_factory=dict)
    value_sources: dict[str, ValueSource] = field(default_factory=dict)
    # Content grouping: values read per page (with the template id and revision they came from),
    # and the cuts and uncertain marks it decided, all keyed by page id.
    page_values: dict[str, dict[str, VariableValue]] = field(default_factory=dict)
    page_value_sources: dict[str, tuple[str, str]] = field(default_factory=dict)
    group_marks: dict[str, GroupMark] = field(default_factory=dict)
    last_export: LastExport | None = None

    def ordered_page_ids(self) -> list[str]:
        return [
            page_id(batch.id, index) for batch in self.batches for index in range(batch.page_count)
        ]

    def _check(self, pid: str) -> str:
        if pid not in self.pages:
            raise KeyError(pid)
        return pid

    def page_at(self, position: int) -> str:
        ordered = self.ordered_page_ids()
        if not 1 <= position <= len(ordered):
            raise IndexError(position)
        return ordered[position - 1]

    def position_of(self, pid: str) -> int:
        return self.ordered_page_ids().index(self._check(pid)) + 1

    def apply_filter(self, page_ids: Iterable[str], every_n: int) -> None:
        if every_n < 1:
            raise ValueError("every_n must be at least 1")
        ids = frozenset(self._check(pid) for pid in page_ids)
        self.filters.append(FilterApplication(ids, every_n))

    def remove_filter(self, page_ids: Iterable[str]) -> None:
        """Take these pages out of every filter; applications left empty are dropped.

        Only `filters` is rewritten (no new field), so an older program opens the result."""
        ids = frozenset(self._check(pid) for pid in page_ids)
        kept = [FilterApplication(f.page_ids - ids, f.every_n) for f in self.filters]
        self.filters = [f for f in kept if f.page_ids]

    def apply_template(self, page_ids: Iterable[str], template_id: str) -> None:
        if not template_id:
            raise ValueError("template_id must not be empty (use remove_template)")
        ids = frozenset(self._check(pid) for pid in page_ids)
        self.templates.append(TemplateApplication(template_id, ids))

    def remove_template(self, page_ids: Iterable[str]) -> None:
        """Take the template off these pages (a later application, so undo stays simple)."""
        ids = frozenset(self._check(pid) for pid in page_ids)
        self.templates.append(TemplateApplication(NO_TEMPLATE, ids))

    def rotate(self, pid: str, degrees: int) -> None:
        """Turn the page; its content-grouping reading was made upright as it was, so it goes
        (the next grouping read reads the page again)."""
        if degrees % 90:
            raise ValueError("rotation must be a multiple of 90")
        total = (self.rotations.get(self._check(pid), 0) + degrees) % 360
        if degrees % 360:
            self.page_values.pop(pid, None)
            self.page_value_sources.pop(pid, None)
        if total:
            self.rotations[pid] = total
        else:
            self.rotations.pop(pid, None)

    def set_group_marks(self, page_ids: Iterable[str], marks: Mapping[str, GroupMark]) -> None:
        """Replace the marks on `page_ids` with `marks` (a new plan over the same pages)."""
        for pid in page_ids:
            self.group_marks.pop(self._check(pid), None)
        for pid, mark in marks.items():
            self.group_marks[self._check(pid)] = mark

    def add_cut(self, pid: str) -> None:
        """Add a cut before `pid`. Raises ValueError if one is already there."""
        mark = self.group_marks.get(self._check(pid))
        if mark is not None and not mark.cut and not self.pages[pid].is_separator:
            if pid in self.manual_cuts:
                raise ValueError(f"cut already at {pid}")
            self.group_marks[pid] = GroupMark("elle", mark.detail, True)
        elif mark is not None and mark.cut:
            raise ValueError(f"cut already at {pid}")
        elif self.pages[self._check(pid)].is_separator:
            if pid not in self.removed_cuts:
                raise ValueError(f"QR page {pid} already cuts")
            self.removed_cuts.discard(pid)
        elif pid in self.manual_cuts:
            raise ValueError(f"cut already at {pid}")
        else:
            self.manual_cuts.add(pid)

    def confirm_mark(self, pid: str) -> None:
        """Staff checked the uncertain mark on `pid`: its cut (or its not cutting) stays, the flag
        goes, and a later grouping keeps it so. Raises ValueError if the page has no such mark."""
        mark = self.group_marks.get(self._check(pid))
        if mark is None or mark.reason not in UNCERTAIN_REASONS:
            raise ValueError(f"no uncertain mark at {pid}")
        self.group_marks[pid] = GroupMark("onaylandi", mark.detail, mark.cut)

    def remove_cut(self, pid: str) -> None:
        """Remove the cut before `pid` (a manual one and a value cut on it go together)."""
        mark = self.group_marks.get(pid)
        removed = False
        if pid in self.manual_cuts:
            self.manual_cuts.discard(pid)
            removed = True
        if mark is not None and mark.cut:
            self.group_marks[pid] = GroupMark("kaldirildi", mark.detail, False)
            removed = True
        if removed:
            return
        if self.pages[self._check(pid)].is_separator and pid not in self.removed_cuts:
            self.removed_cuts.add(pid)
        else:
            raise ValueError(f"no cut at {pid}")

    def move_batch(self, batch_id: str, index: int) -> None:
        batch = self.get_batch(batch_id)
        if not 0 <= index < len(self.batches):
            raise IndexError(index)
        self.batches.remove(batch)
        self.batches.insert(index, batch)

    def remove_batch(self, batch_id: str) -> None:
        batch = self.get_batch(batch_id)
        self.batches.remove(batch)
        gone = {page_id(batch.id, i) for i in range(batch.page_count)}
        for pid in gone:
            self.pages.pop(pid, None)
            self.rotations.pop(pid, None)
        for edits in (self.deleted, self.restored, self.manual_cuts, self.removed_cuts):
            edits -= gone
        kept = [FilterApplication(f.page_ids - gone, f.every_n) for f in self.filters]
        self.filters = [f for f in kept if f.page_ids]
        applied = [TemplateApplication(t.template_id, t.page_ids - gone) for t in self.templates]
        self.templates = [t for t in applied if t.page_ids]
        for pid in gone:
            self.values.pop(pid, None)
            self.read_errors.pop(pid, None)
            self.value_sources.pop(pid, None)
            self.page_values.pop(pid, None)
            self.page_value_sources.pop(pid, None)
            self.group_marks.pop(pid, None)

    def attach_batch(self, batch: Batch, pages: list[PageInfo]) -> None:
        """Add an analyzed batch (see JobStore.prepare_batch) at the end."""
        if any(b.id == batch.id for b in self.batches):
            raise ValueError(f"batch {batch.id} already in the job")
        self.batches.append(batch)
        for index, info in enumerate(pages):
            self.pages[page_id(batch.id, index)] = info

    def get_batch(self, batch_id: str) -> Batch:
        for batch in self.batches:
            if batch.id == batch_id:
                return batch
        raise KeyError(batch_id)

    def delete_page(self, pid: str) -> None:
        self.deleted.add(self._check(pid))

    def undelete_page(self, pid: str) -> None:
        self.deleted.discard(self._check(pid))

    def restore_empty(self, pid: str) -> None:
        self.restored.add(self._check(pid))

    def unrestore_empty(self, pid: str) -> None:
        self.restored.discard(self._check(pid))


def apply_page_sizes(job: Job, sizes: dict[str, tuple[float, float]]) -> int:
    """Set the sizes (millimetres) of the pages whose size is unknown; known sizes stay.
    Returns how many pages got one. Housekeeping, not an edit: no undo step."""
    filled = 0
    for pid, (width, height) in sizes.items():
        info = job.pages.get(pid)
        if info is None or info.has_size or not (width > 0 and height > 0):
            continue
        job.pages[pid] = replace(info, width_mm=width, height_mm=height)
        filled += 1
    return filled


def carry_page_sizes(source: Job, target: Job) -> int:
    """Copy the sizes `source` knows into the pages of `target` that do not know theirs (an
    undo step restores a job from before the sizes were read; it must not forget them)."""
    return apply_page_sizes(target, {pid: (info.width_mm, info.height_mm)
                                     for pid, info in source.pages.items() if info.has_size})


def edit_snapshot(job: Job) -> dict:
    """The job as a dict for an undo step: everything but the page readings of content grouping
    (`page_values`, `page_value_sources`). Those are machine data, can be large (hours of
    reading), and an undo must never drop them; `carry_page_readings` puts them back."""
    return job_to_dict(replace(job, page_values={}, page_value_sources={}))


def carry_page_readings(source: Job, target: Job) -> None:
    """Give `target` (a job restored from an undo step) the page readings `source` has now."""
    target.page_values = source.page_values
    target.page_value_sources = source.page_value_sources


# What the machine fills in, not the person: page sizes, ink and separator guesses, read errors
# and where a value was read from. A window filling them later is not an edit.
_NOT_EDITED = ("pages", "read_errors", "value_sources", "page_values", "page_value_sources")


def job_state(job: Job) -> str:
    """A fingerprint of what the person edits: files, deleted and restored pages, rotations, cuts,
    filters, templates, values, group marks and the name. Two jobs with the same text were edited
    the same, so a changed text means the job was edited. Page sizes, read errors, value sources
    and per-page values are left out: a window filling them later is not an edit. Group marks are
    only in the text when there are any, so jobs without them keep the fingerprint they had.
    Used to tell whether the last export still describes the job (print subtitle) and whether
    retention may delete it (Q-33)."""
    data = {key: value for key, value in _job_dict(job).items() if key not in _NOT_EDITED}
    text = json.dumps(data, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def edited_after_export(job: Job) -> bool:
    """True when the job changed after its last export. A job from before the state was kept
    (empty state) counts as unchanged; a never exported job is not "edited after export"."""
    last = job.last_export
    return bool(last is not None and last.state and job_state(job) != last.state)


def job_to_dict(job: Job) -> dict:
    data = _job_dict(job)
    if job.last_export is not None:  # absent when never exported: the file stays as before
        last = job.last_export
        data["last_export"] = {"at": last.at, "folder": last.folder,
                               "documents": last.documents, "needing_check": last.needing_check}
        if last.state:
            data["last_export"]["state"] = last.state
    return data


def _job_dict(job: Job) -> dict:
    data = _base_job_dict(job)
    if job.page_values:  # the grouping fields are omitted when empty: old files stay as they were
        data["page_values"] = {
            pid: {name: _value_to_dict(value) for name, value in values.items()}
            for pid, values in job.page_values.items()
        }
    if job.page_value_sources:
        data["page_value_sources"] = {
            pid: [template_id, revision]
            for pid, (template_id, revision) in job.page_value_sources.items()
        }
    if job.group_marks:
        data["group_marks"] = {
            pid: {"reason": m.reason, "detail": m.detail, "cut": m.cut}
            for pid, m in job.group_marks.items()
        }
    return data


def _base_job_dict(job: Job) -> dict:
    return {
        "version": JOB_FORMAT_VERSION,
        "id": job.id,
        "name": job.name,
        "batches": [
            {"id": b.id, "file_name": b.file_name, "page_count": b.page_count} for b in job.batches
        ],
        "pages": {
            pid: {"ink_ratio": info.ink_ratio, "is_separator": info.is_separator,
                  "width_mm": round(info.width_mm, 1), "height_mm": round(info.height_mm, 1)}
            for pid, info in job.pages.items()
        },
        "drop_empty": job.drop_empty,
        "deleted": sorted(job.deleted),
        "restored": sorted(job.restored),
        "rotations": dict(sorted(job.rotations.items())),
        "manual_cuts": sorted(job.manual_cuts),
        "removed_cuts": sorted(job.removed_cuts),
        "filters": [{"page_ids": sorted(f.page_ids), "every_n": f.every_n} for f in job.filters],
        "templates": [
            {"template_id": t.template_id, "page_ids": sorted(t.page_ids)} for t in job.templates
        ],
        "values": {
            pid: {name: _value_to_dict(value) for name, value in values.items()}
            for pid, values in job.values.items()
        },
        "read_errors": dict(job.read_errors),
        "value_sources": {
            pid: {"page_ids": list(s.page_ids), "template_id": s.template_id,
                  "revision": s.revision}
            for pid, s in job.value_sources.items()
        },
    }


def _value_to_dict(value: VariableValue) -> dict:
    return {
        "value": value.value,
        "confidence": value.confidence,
        "section": value.section,
        "flagged": value.flagged,
        "suggestion": value.suggestion,
        "edited": value.edited,
        "readings": [
            {"section": r.section, "text": r.text, "confidence": r.confidence, "problem": r.problem}
            for r in value.readings
        ],
    }


def _value_from_dict(data: dict) -> VariableValue:
    return VariableValue(
        value=data["value"],
        confidence=data["confidence"],
        section=data["section"],
        flagged=data["flagged"],
        suggestion=data.get("suggestion", ""),
        readings=tuple(
            SectionReading(r["section"], r["text"], r["confidence"], r.get("problem"))
            for r in data.get("readings", [])
        ),
        edited=data.get("edited", False),
    )


def job_from_dict(data: dict) -> Job:
    if data.get("version") not in (1, JOB_FORMAT_VERSION):  # version 1 had no templates
        raise ValueError(f"unsupported job format version: {data.get('version')}")
    return Job(
        id=data["id"],
        name=data["name"],
        batches=[Batch(b["id"], b["file_name"], b["page_count"]) for b in data["batches"]],
        pages={
            pid: PageInfo(p["ink_ratio"], p["is_separator"], _size(p.get("width_mm")),
                          _size(p.get("height_mm")))
            for pid, p in data["pages"].items()
        },
        drop_empty=data["drop_empty"],
        deleted=set(data["deleted"]),
        restored=set(data["restored"]),
        rotations={pid: int(deg) for pid, deg in data["rotations"].items()},
        manual_cuts=set(data["manual_cuts"]),
        removed_cuts=set(data["removed_cuts"]),
        filters=[
            FilterApplication(frozenset(f["page_ids"]), f["every_n"]) for f in data["filters"]
        ],
        templates=[
            TemplateApplication(t["template_id"], frozenset(t["page_ids"]))
            for t in data.get("templates", [])
        ],
        values={
            pid: {name: _value_from_dict(v) for name, v in values.items()}
            for pid, values in data.get("values", {}).items()
        },
        read_errors=dict(data.get("read_errors", {})),
        value_sources={
            pid: ValueSource(tuple(s["page_ids"]), s["template_id"], s.get("revision", ""))
            for pid, s in data.get("value_sources", {}).items()
        },
        page_values={
            pid: {name: _value_from_dict(v) for name, v in values.items()}
            for pid, values in data.get("page_values", {}).items()
        },
        page_value_sources={
            pid: (str(s[0]), str(s[1])) for pid, s in data.get("page_value_sources", {}).items()
        },
        group_marks={
            pid: GroupMark(str(m["reason"]), str(m.get("detail", "")), bool(m.get("cut", False)))
            for pid, m in data.get("group_marks", {}).items()
        },
        last_export=_last_export_from_dict(data.get("last_export")),
    )


def _size(value) -> float:
    """A stored page size; a missing or damaged one reads as 0.0 (unknown), never an error."""
    try:
        size = float(value)
    except (TypeError, ValueError):
        return 0.0
    return size if 0 < size < float("inf") else 0.0


def _last_export_from_dict(data) -> LastExport | None:
    if not isinstance(data, dict):
        return None
    try:
        return LastExport(str(data["at"]), str(data["folder"]), int(data["documents"]),
                          int(data["needing_check"]), str(data.get("state", "")))
    except (KeyError, TypeError, ValueError):
        return None  # a damaged field never stops the job from opening
