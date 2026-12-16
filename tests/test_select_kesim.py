"""Task 5: uncertain cuts in the export checks, in Güven and the kind `kesim`."""

import pytest
from fakes import job_from_kinds

from evrakci.pipeline.export import plan_export
from evrakci.pipeline.job import GroupMark
from evrakci.pipeline.select import (
    GUVEN_CHECKS,
    GUVEN_DEFAULT,
    GUVEN_WORDS,
    Criterion,
    evaluate,
    kinds,
)


def make_job():
    job = job_from_kinds({"a": "pppqpppqpppq"})  # three documents of three pages
    pids = job.ordered_page_ids()
    return job, pids


def mark(job, pid, reason, cut=False):
    job.group_marks[pid] = GroupMark(reason, "", cut)


def kesim(job, **params):
    return evaluate(job, Criterion("kesim", params))


def test_check_is_added_for_a_document_with_an_uncertain_mark():
    job, pids = make_job()
    mark(job, pids[5], "benzer")  # last page of the second document
    items = plan_export(job, {})
    assert [("belirsiz kesim" in i.checks) for i in items] == [False, True, False]


def test_kaldirildi_elle_and_degisti_are_not_uncertain():
    job, pids = make_job()
    for pid, reason in ((pids[0], "kaldirildi"), (pids[4], "elle"), (pids[8], "degisti")):
        mark(job, pid, reason)
    assert all("belirsiz kesim" not in i.checks for i in plan_export(job, {}))
    assert kesim(job).page_ids == ()


def test_guven_default_matches_the_document_with_the_check():
    job, pids = make_job()
    mark(job, pids[5], "benzer")
    assert "belirsiz kesim" in GUVEN_CHECKS and "belirsiz kesim" in GUVEN_DEFAULT
    assert GUVEN_WORDS["belirsiz kesim"] == "Belirsiz kesim"
    match = evaluate(job, Criterion("guven"), templates={})
    assert match.documents == 1
    assert match.reasons["belirsiz kesim"] == 1
    assert match.page_ids == (pids[5],)  # the marked page


def test_guven_belge_pages_take_the_whole_document():
    job, pids = make_job()
    mark(job, pids[5], "benzer")
    match = evaluate(job, Criterion("guven", {"checks": ["belirsiz kesim"], "pages": "belge"}),
                     templates={})
    assert match.page_ids == tuple(pids[4:7])


def test_kesim_matches_only_marked_pages_by_reason():
    job, pids = make_job()
    mark(job, pids[1], "karisik")
    mark(job, pids[2], "benzer")
    mark(job, pids[6], "okunamadi")
    every = kesim(job)
    assert every.page_ids == (pids[1], pids[2], pids[6])
    assert every.documents == 2
    assert every.reasons == {"karisik": 1, "benzer": 1, "okunamadi": 1}
    only = kesim(job, reasons=["benzer", "okunamadi"])
    assert only.page_ids == (pids[2], pids[6])
    assert only.reasons == {"benzer": 1, "okunamadi": 1}
    assert only.documents == 2


def test_kesim_skips_pages_outside_documents():
    job, pids = make_job()
    mark(job, pids[3], "benzer")  # a QR separator
    mark(job, pids[0], "benzer")
    job.deleted.add(pids[0])
    assert kesim(job).page_ids == ()


def test_kesim_registered_and_rejects_unknown_reasons():
    assert "kesim" in kinds()
    with pytest.raises(ValueError):
        kesim(make_job()[0], reasons=["elle"])
