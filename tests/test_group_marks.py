import pytest
from fakes import job_from_kinds

from evrakci.pipeline.cuts import compute_documents, cut_kinds
from evrakci.pipeline.job import (
    UNCERTAIN_REASONS,
    GroupMark,
    job_from_dict,
    job_state,
    job_to_dict,
)
from evrakci.pipeline.templates.values import VariableValue


def ids(docs):
    return [list(d.page_ids) for d in docs]


def make(kinds="ppppp"):
    return job_from_kinds({"a": kinds})


def value(text="x"):
    return VariableValue(value=text, confidence=0.9, section="s", flagged=False)


def test_uncertain_reasons():
    assert UNCERTAIN_REASONS == (
        "karisik", "benzer", "tek_sayfa", "okunamadi", "aralik", "tekrar")


def test_split_cuts_at_a_value_mark_with_kind_deger():
    job = make()
    job.group_marks["a/2"] = GroupMark("benzer", "", True)
    assert ids(compute_documents(job)) == [["a/0", "a/1"], ["a/2", "a/3", "a/4"]]
    assert cut_kinds(job) == {"a/0": "start", "a/2": "deger"}


def test_mark_without_cut_does_not_cut():
    job = make()
    job.group_marks["a/2"] = GroupMark("karisik", "x", False)
    assert ids(compute_documents(job)) == [["a/0", "a/1", "a/2", "a/3", "a/4"]]


def test_mark_cut_on_left_out_page_cuts_before_next_kept_page():
    job = make()
    job.group_marks["a/2"] = GroupMark("benzer", "", True)
    job.delete_page("a/2")
    assert ids(compute_documents(job)) == [["a/0", "a/1"], ["a/3", "a/4"]]
    assert cut_kinds(job)["a/3"] == "deger"


def test_manual_cut_and_mark_on_one_page_give_one_manual_cut():
    job = make()
    job.manual_cuts.add("a/2")
    job.group_marks["a/2"] = GroupMark("benzer", "", True)
    assert ids(compute_documents(job)) == [["a/0", "a/1"], ["a/2", "a/3", "a/4"]]
    assert cut_kinds(job)["a/2"] == "manual"


def test_remove_cut_sets_kaldirildi_and_add_cut_cuts_again():
    job = make()
    job.group_marks["a/2"] = GroupMark("benzer", "ayrıntı", True)
    job.remove_cut("a/2")
    assert job.group_marks["a/2"] == GroupMark("kaldirildi", "ayrıntı", False)
    assert len(compute_documents(job)) == 1
    job.add_cut("a/2")
    assert job.group_marks["a/2"] == GroupMark("elle", "ayrıntı", True)
    assert ids(compute_documents(job)) == [["a/0", "a/1"], ["a/2", "a/3", "a/4"]]
    assert "a/2" not in job.manual_cuts


def test_add_cut_on_a_cutting_mark_is_a_duplicate():
    job = make()
    job.group_marks["a/2"] = GroupMark("benzer", "", True)
    with pytest.raises(ValueError):
        job.add_cut("a/2")


def test_remove_cut_removes_manual_cut_and_mark_cut_together():
    job = make()
    job.manual_cuts.add("a/2")
    job.group_marks["a/2"] = GroupMark("benzer", "", True)
    job.remove_cut("a/2")
    assert "a/2" not in job.manual_cuts
    assert job.group_marks["a/2"].cut is False
    assert len(compute_documents(job)) == 1


def test_remove_cut_without_any_cut_raises():
    job = make()
    job.group_marks["a/2"] = GroupMark("karisik", "", False)
    with pytest.raises(ValueError):
        job.remove_cut("a/2")


def test_set_group_marks_replaces_marks_on_the_given_pages():
    job = make()
    job.group_marks["a/0"] = GroupMark("benzer", "", True)
    job.group_marks["a/4"] = GroupMark("karisik", "", False)
    job.set_group_marks(["a/0", "a/1", "a/2"], {"a/2": GroupMark("tek_sayfa", "", True)})
    assert job.group_marks == {
        "a/2": GroupMark("tek_sayfa", "", True),
        "a/4": GroupMark("karisik", "", False),
    }


def test_round_trip_of_all_three_fields():
    job = make()
    job.page_values["a/1"] = {"VKN": value("123")}
    job.page_value_sources["a/1"] = ("tpl", "rev1")
    job.group_marks["a/2"] = GroupMark("benzer", "d", True)
    data = job_to_dict(job)
    assert data["page_value_sources"] == {"a/1": ["tpl", "rev1"]}
    back = job_from_dict(data)
    assert back.page_values == job.page_values
    assert back.page_value_sources == {"a/1": ("tpl", "rev1")}
    assert back.group_marks == job.group_marks
    assert job_to_dict(back) == data


def test_job_without_the_fields_serialises_without_the_keys():
    data = job_to_dict(make())
    for key in ("page_values", "page_value_sources", "group_marks"):
        assert key not in data
    back = job_from_dict(data)
    assert (back.page_values, back.page_value_sources, back.group_marks) == ({}, {}, {})


def test_job_state_of_a_job_without_marks_is_unchanged():
    job = make("ppqpp")
    job.manual_cuts.add("a/3")
    job.name = "x"
    assert job_state(job) == "2f87f3b67ecd99e5"  # computed before group_marks existed


def test_job_state_follows_marks_not_page_values():
    job = make()
    before = job_state(job)
    job.page_values["a/0"] = {"VKN": value()}
    job.page_value_sources["a/0"] = ("tpl", "r")
    assert job_state(job) == before
    job.group_marks["a/2"] = GroupMark("benzer", "", True)
    with_mark = job_state(job)
    assert with_mark != before
    job.group_marks["a/2"] = GroupMark("kaldirildi", "", False)
    assert job_state(job) not in (before, with_mark)


def test_remove_batch_drops_its_marks_and_page_values():
    job = make()
    job.group_marks["a/2"] = GroupMark("benzer", "", True)
    job.page_values["a/1"] = {"VKN": value()}
    job.page_value_sources["a/1"] = ("tpl", "r")
    job.remove_batch("a")
    assert not (job.group_marks or job.page_values or job.page_value_sources)


def test_rotating_a_page_drops_its_page_reading_so_it_is_read_again():
    job = make()
    for pid in ("a/0", "a/1"):
        job.page_values[pid] = {"k": value()}
        job.page_value_sources[pid] = ("t1", "r")
    job.rotate("a/0", 90)
    assert "a/0" not in job.page_values and "a/0" not in job.page_value_sources
    assert job.page_values["a/1"] and job.page_value_sources["a/1"] == ("t1", "r")
