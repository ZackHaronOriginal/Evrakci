"""The plan file of content grouping: what `build_plan` proposes, what staff may edit, and what
`apply_plan` writes back into the job (spec sections 6 and 7)."""

from __future__ import annotations

import contextlib
import dataclasses
import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from evrakci.pipeline.cuts import compute_documents
from evrakci.pipeline.job import (
    STAFF_REASONS,
    UNCERTAIN_REASONS,
    GroupMark,
    Job,
    job_state,
    parse_page_id,
)
from evrakci.pipeline.naming import build_name
from evrakci.pipeline.review import store_reading
from evrakci.pipeline.runs import RANGE_EDGE_DETAIL, propose_groups, vote
from evrakci.pipeline.templates.model import Template, template_revision
from evrakci.pipeline.templates.values import VariableValue

__all__ = ["ApplyResult", "PlanError", "apply_plan", "build_plan", "read_plan", "summary_text",
           "write_plan"]

FORMAT = "evrakci-plan"
VERSION = 1
_VALUE_STARTS = ("degisti", "karisik", "elle", "tekrar", "okunamadi")
_KEPT_MARKS = (*UNCERTAIN_REASONS, "kaldirildi", "onaylandi")


class PlanError(Exception):
    """The plan cannot be read or applied; the message is one Turkish sentence for the person."""


@dataclass(frozen=True)
class ApplyResult:
    documents: int
    uncertain: int
    edited_values: int


def _shown(value: VariableValue) -> str:
    """The text a vote offers: its value, or its suggestion when it is flagged."""
    return value.suggestion if value.flagged else value.value


def build_plan(job: Job, template: Template, page_ids: Sequence[str],
               batch_names: Mapping[str, str], lists=None,
               skipped: frozenset[str] = frozenset()) -> dict:
    """The plan for `page_ids` (their page values must be read already, but for the `skipped`
    pages the fast split left unread). Changes nothing."""
    groups = propose_groups(job, template, page_ids, skipped)
    required = {v.name for v in template.variables if v.required}
    position = {pid: number for number, pid in enumerate(job.ordered_page_ids(), 1)}
    plan_pages = [pid for group in groups for pid in group.page_ids]
    plan = {
        "format": FORMAT, "version": VERSION,
        "job_id": job.id, "job_state": job_state(job),
        "created": datetime.now().isoformat(timespec="seconds"),
        "template": {"id": template.id, "name": template.name,
                     "revision": template_revision(template, lists)},
        "variables": {v.key: {"name": v.name, "group_key": v.group_key,
                              **({"firm_name": True} if v.firm_name else {})}
                      for v in template.variables},
        "pages": [{
            "page": pid, "position": position[pid],
            "file": batch_names.get(parse_page_id(pid)[0], ""),
            "values": {key: {"text": value.value, "confidence": value.confidence,
                             "flagged": value.flagged}
                       for key, value in ({} if pid in skipped
                                          else job.page_values.get(pid, {})).items()},
            **({"skipped": True} if pid in skipped else {}),
        } for pid in plan_pages],
        "groups": [],
    }
    firms: dict[tuple[str, int | None], int] = {}  # numbered by first appearance
    for number, group in enumerate(groups, 1):
        # a document no page of which says its firm counts as a firm of its own
        firm = firms.setdefault(("firm", group.firm) if group.firm is not None
                                else ("document", number), len(firms) + 1)
        votes = vote(template, [job.page_values[p] for p in group.page_ids
                                if p in job.page_values and p not in skipped])
        by_name = {v.name: votes[v.key].value for v in template.variables if v.key in votes}
        name, _ = build_name(template.filename_pattern, by_name, required)
        plan["groups"].append({
            "number": number, "pages": list(group.page_ids), "start": group.start,
            "firm": firm,
            "marks": [{"page": pid, "reason": mark.reason, "detail": mark.detail}
                      for pid, mark in group.marks.items()],
            "values": {key: {"value": _shown(v.value), "voted": _shown(v.value),
                             "support": v.support, "of": v.of, "flagged": v.value.flagged}
                       for key, v in votes.items()},
            "name": name or "",
        })
    return plan


def summary_text(plan: dict) -> str:
    uncertain = sum(1 for group in plan["groups"] for mark in group["marks"]
                    if mark["reason"] in UNCERTAIN_REASONS)
    return f"{len(plan['groups'])} belge, {uncertain} belirsiz kesim"


def write_plan(plan: dict, path: Path) -> None:
    path = Path(path)
    text = json.dumps(plan, ensure_ascii=False, indent=1)
    temporary = path.with_name(path.name + ".tmp")
    try:
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, path)
    except OSError as error:
        with contextlib.suppress(OSError):
            temporary.unlink()
        raise PlanError("Plan dosyası yazılamadı.") from error


def _check_header(plan: object) -> None:
    if not isinstance(plan, dict) or plan.get("format") != FORMAT:
        raise PlanError("Bu dosya bir Evrakçı planı değil.")
    if plan.get("version") != VERSION:
        raise PlanError("Plan dosyasının sürümü bu programla uyuşmuyor.")


def read_plan(path: Path) -> dict:
    try:
        plan = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as error:
        raise PlanError("Plan dosyası okunamadı.") from error
    except ValueError as error:
        raise PlanError("Plan dosyası geçerli bir JSON dosyası değil.") from error
    _check_header(plan)
    return plan


def _staff_only(job: Job) -> Job:
    """The job as staff left it: marks made by an earlier grouping are replaced by a plan."""
    staff = {pid: mark for pid, mark in job.group_marks.items()
             if mark.reason in STAFF_REASONS}
    return dataclasses.replace(job, group_marks=staff)


def _checked_groups(job: Job, template: Template, plan: dict,
                    lists=None) -> list[tuple[list[str], dict]]:
    """All of the plan's checks; returns [(group page ids, group dict)]."""
    _check_header(plan)
    try:
        groups = [(list(group["pages"]), group) for group in plan["groups"]]
        plan_pages = [page["page"] for page in plan["pages"]]
        stored = plan["template"]
        if plan["job_id"] != job.id:
            raise PlanError("Bu plan başka bir iş için oluşturulmuş.")
        if stored["id"] != template.id:
            raise PlanError("Plan başka bir şablonla oluşturulmuş.")
        if stored["revision"] != template_revision(template, lists):
            raise PlanError("Şablon plan oluşturulduktan sonra değişti; planı yeniden oluşturun.")
        if plan["job_state"] != job_state(job):
            raise PlanError("İş plan oluşturulduktan sonra değişti; planı yeniden oluşturun.")
        for pages, group in groups:
            if not pages or not all(isinstance(p, str) for p in pages):
                raise PlanError("Plandaki her grupta en az bir sayfa olmalı.")
            firm = group.get("firm")
            if firm is not None and (isinstance(firm, bool) or not isinstance(firm, int)):
                raise PlanError("Plandaki firma numarası bir tam sayı olmalı.")
            if not all(m["page"] in pages and isinstance(m["reason"], str)
                       for m in group.get("marks", [])):
                raise PlanError("Plandaki bir işaret, grubunda olmayan bir sayfaya bağlı.")
    except (KeyError, TypeError, AttributeError) as error:
        raise PlanError("Plan dosyası bozuk veya eksik.") from error
    if [p for pages, _ in groups for p in pages] != plan_pages:
        raise PlanError("Plandaki gruplar plandaki sayfaları sırayla ve eksiksiz kapsamıyor.")
    rank = {pid: number for number, pid in enumerate(job.ordered_page_ids())}
    if any(p not in rank for p in plan_pages):
        raise PlanError("Planda bu işte olmayan bir sayfa var.")
    if any(rank[a] >= rank[b] for a, b in zip(plan_pages, plan_pages[1:], strict=False)):
        raise PlanError("Plandaki sayfalar işteki sırada değil.")
    documents = compute_documents(_staff_only(job))
    in_documents = {pid for document in documents for pid in document.page_ids}
    wanted = set(plan_pages)
    if not wanted <= in_documents:
        raise PlanError("Planda bir belgeye girmeyen (silinmiş ya da ayraç) sayfa var.")
    if plan_pages:
        low, high = rank[plan_pages[0]], rank[plan_pages[-1]]
        if any(low < rank[p] < high and p not in wanted for p in in_documents):
            raise PlanError("Plan, sayfa aralığındaki bazı sayfaları kapsamıyor.")
    if any(pid in wanted for application in job.filters for pid in application.page_ids):
        raise PlanError("Bu sayfalarda 'her N sayfa' süzgeci var; önce kaldırın.")
    starts = {pages[0] for pages, _ in groups}
    for document in documents:
        first = next((p for p in document.page_ids if p in wanted), None)
        if first is not None and first not in starts:
            raise PlanError("Plan, var olan bir belge sınırını (QR, elle kesim) aşıyor.")
    return groups


def _group_marks(job: Job, groups: list[tuple[list[str], dict]]) -> dict[str, GroupMark]:
    """The marks to store: cuts from the groups' positions, the plan's marks elsewhere."""
    existing = {d.page_ids[0] for d in compute_documents(_staff_only(job))}
    marks: dict[str, GroupMark] = {}
    for pages, group in groups:
        listed = {m["page"]: m for m in group.get("marks", [])}
        for pid in pages:
            item = listed.get(pid)
            detail = str(item.get("detail", "")) if item else ""
            if pid != pages[0]:
                if item is not None and item["reason"] in _KEPT_MARKS:
                    marks[pid] = GroupMark(item["reason"], detail, False)
            elif pid not in existing:
                start = group.get("start")
                if start == "aralik":  # a machine cut: a later plan over more pages recomputes it
                    marks[pid] = GroupMark("aralik", RANGE_EDGE_DETAIL, True)
                elif start in _VALUE_STARTS:
                    marks[pid] = GroupMark(start, detail, True)
                else:
                    marks[pid] = GroupMark("elle", "", True)
            elif (staff := job.group_marks.get(pid)) is not None and staff.cut:
                marks[pid] = staff  # staff's own cut stays
            elif item is not None and item["reason"] in _KEPT_MARKS:
                marks[pid] = GroupMark(item["reason"], detail, False)
    return marks


def _group_values(template: Template, job: Job, pages: list[str], group: dict,
                  skipped: frozenset[str] = frozenset()) -> dict[str, VariableValue]:
    votes = vote(template, [job.page_values[p] for p in pages
                            if p in job.page_values and p not in skipped])
    values = {}
    for key, item in group.get("values", {}).items():
        if key not in {v.key for v in template.variables}:
            continue
        text, voted = str(item["value"]), str(item["voted"])
        outcome = votes.get(key)
        if text != voted:  # staff typed it: a correction that wins over later reads
            values[key] = VariableValue(text, 1.0, None, False, edited=True)
        elif outcome is not None and _shown(outcome.value) == voted:
            values[key] = outcome.value
        elif voted or outcome is not None:
            # The vote over the pages as applied (pages moved by hand, a re-read) no longer says
            # what the plan showed: it waits for a look, the plan's text offered as suggestion.
            readings = outcome.value.readings if outcome is not None else ()
            suggestion = voted or _shown(outcome.value)
            values[key] = VariableValue("", 0.0, None, True, suggestion, readings)
    for variable in template.variables:  # nothing read on any page: read, but unreadable
        values.setdefault(variable.key, VariableValue("", 0.0, None, True, "", ()))
    return values


def apply_plan(job: Job, template: Template, plan: dict, lists=None) -> ApplyResult:
    """Write the plan into the job: apply the template, store the cuts as group marks and the
    voted (or edited) values on the documents. Every check comes first; a refusal changes
    nothing."""
    groups = _checked_groups(job, template, plan, lists)
    marks = _group_marks(job, groups)
    try:
        # pages the fast split left unread: any values they hold are from an earlier read
        skipped = frozenset(page["page"] for page in plan["pages"] if page.get("skipped"))
        values = {tuple(pages): _group_values(template, job, pages, group, skipped)
                  for pages, group in groups}
    except (KeyError, TypeError, AttributeError) as error:
        raise PlanError("Plan dosyası bozuk veya eksik.") from error
    plan_pages = [p for pages, _ in groups for p in pages]
    for pid in skipped:  # an earlier read's values (left unread now) must not vote later on
        job.page_values.pop(pid, None)
        job.page_value_sources.pop(pid, None)
    job.apply_template(plan_pages, template.id)
    job.set_group_marks(plan_pages, marks)
    edited = 0
    for document in compute_documents(job):
        stored = values.get(document.page_ids)
        if stored is None:
            continue
        edited += sum(1 for v in stored.values() if v.edited)
        store_reading(job, document, template.id, stored, template_revision(template, lists))
    uncertain = sum(1 for m in marks.values() if m.reason in UNCERTAIN_REASONS)
    return ApplyResult(len(groups), uncertain, edited)
