import copy
import dataclasses
import json

import pytest
from fakes import job_from_kinds

from evrakci.pipeline.cuts import compute_documents, current_values, cut_kinds
from evrakci.pipeline.job import GroupMark, job_state, job_to_dict
from evrakci.pipeline.plan import (
    PlanError,
    apply_plan,
    build_plan,
    read_plan,
    summary_text,
    write_plan,
)
from evrakci.pipeline.review import store_reading
from evrakci.pipeline.templates.model import Template, template_revision
from evrakci.pipeline.templates.values import SectionReading, VariableValue


def make_template():
    template = Template("t1", "Deneme")
    template.add_variable("VKN", required=True)
    template.set_group_key("VKN", True)
    template.add_variable("Ünvan")
    template.set_pattern("{VKN} - {Ünvan}")
    return template


def val(text, confidence=0.9):
    return VariableValue(text, confidence, 0, False, "", (SectionReading(0, text, confidence),))


def make_job(texts, kinds=None, titles=None):
    template = make_template()
    job = job_from_kinds({"a": kinds or "p" * len(texts)})
    key, title = (v.key for v in template.variables)
    for pid, text in zip(job.ordered_page_ids(), texts, strict=True):
        if text is None:
            continue
        job.page_values[pid] = {key: val(text), title: val((titles or {}).get(text, "X"))}
    return job, template


def plan_of(job, template):
    ids = job.ordered_page_ids()
    return build_plan(job, template, ids, {b.id: b.file_name for b in job.batches})


def roundtrip(plan, tmp_path):
    write_plan(plan, tmp_path / "plan.json")
    return read_plan(tmp_path / "plan.json")


def shape(job):
    return [[p.split("/")[1] for p in d.page_ids] for d in compute_documents(job)]


def test_build_shape():
    job, template = make_job(["AAAA"] * 2 + ["BBBB"] * 2)
    plan = plan_of(job, template)
    assert plan["format"] == "evrakci-plan" and plan["version"] == 1
    assert plan["job_id"] == job.id
    assert plan["template"] == {
        "id": "t1", "name": "Deneme", "revision": template_revision(template)}
    assert [g["pages"] for g in plan["groups"]] == [["a/0", "a/1"], ["a/2", "a/3"]]
    assert [g["start"] for g in plan["groups"]] == ["start", "degisti"]
    assert plan["pages"][1]["file"] == "a.pdf" and plan["pages"][1]["position"] == 2
    key = template.variables[0].key
    assert plan["variables"][key] == {"name": "VKN", "group_key": True}
    assert plan["groups"][0]["values"][key] == {
        "value": "AAAA", "voted": "AAAA", "support": 2, "of": 2, "flagged": False}
    assert plan["groups"][0]["name"] == "AAAA - X"
    assert plan["pages"][0]["values"][key]["text"] == "AAAA"


def test_summary_text():
    job, template = make_job(["AAAA", "AAAA", "AAAB", "AAAA"])
    plan = plan_of(job, template)
    assert summary_text(plan) == f"{len(plan['groups'])} belge, 1 belirsiz kesim"


def test_write_read_utf8(tmp_path):
    job, template = make_job(["AAAA", "BBBB"], titles={"AAAA": "ÖRNEK ŞTİ", "BBBB": "Y"})
    plan = plan_of(job, template)
    path = tmp_path / "plan.json"
    write_plan(plan, path)
    assert "ÖRNEK ŞTİ" in path.read_text(encoding="utf-8")
    assert read_plan(path) == plan
    assert not list(tmp_path.glob("*.tmp"))


def test_read_plan_refuses_bad_files(tmp_path):
    path = tmp_path / "p.json"
    path.write_text("not json", encoding="utf-8")
    with pytest.raises(PlanError):
        read_plan(path)
    path.write_text(json.dumps({"format": "other", "version": 1}), encoding="utf-8")
    with pytest.raises(PlanError):
        read_plan(path)
    path.write_text(json.dumps({"format": "evrakci-plan", "version": 2}), encoding="utf-8")
    with pytest.raises(PlanError):
        read_plan(path)
    with pytest.raises(PlanError):
        read_plan(tmp_path / "missing.json")


def test_apply_roundtrip(tmp_path):
    job, template = make_job(["AAAA"] * 3 + ["BBBB"] * 2)
    plan = roundtrip(plan_of(job, template), tmp_path)
    result = apply_plan(job, template, plan)
    assert shape(job) == [["0", "1", "2"], ["3", "4"]]
    assert (result.documents, result.uncertain, result.edited_values) == (2, 0, 0)
    key = template.variables[0].key
    docs = compute_documents(job)
    assert current_values(job, docs[1])[key].value == "BBBB"
    assert not current_values(job, docs[1])[key].edited
    assert cut_kinds(job)[docs[1].page_ids[0]] == "deger"
    assert job.group_marks["a/3"] == GroupMark("degisti", job.group_marks["a/3"].detail, True)
    assert job.templates and job.templates[-1].template_id == "t1"


def test_apply_keeps_uncertain_marks(tmp_path):
    job, template = make_job(["AAAA", "AAAA", "AAAB", "AAAA"])
    plan = roundtrip(plan_of(job, template), tmp_path)
    result = apply_plan(job, template, plan)
    assert shape(job) == [["0", "1", "2", "3"]]
    assert result.uncertain == 1
    assert job.group_marks["a/2"].reason == "benzer" and not job.group_marks["a/2"].cut


def test_hand_moved_boundary():
    job, template = make_job(["AAAA"] * 3 + ["BBBB"] * 3)
    plan = plan_of(job, template)
    plan["groups"][0]["pages"].pop()
    plan["groups"][1]["pages"].insert(0, "a/2")
    plan["groups"][1]["start"] = "degisti"
    apply_plan(job, template, plan)
    assert shape(job) == [["0", "1"], ["2", "3", "4", "5"]]
    assert job.group_marks["a/2"].cut and job.group_marks["a/2"].reason == "degisti"
    assert "a/3" not in job.group_marks or not job.group_marks["a/3"].cut


def test_hand_split_gets_elle_mark():
    job, template = make_job(["AAAA"] * 4)
    plan = plan_of(job, template)
    group = plan["groups"][0]
    second = copy.deepcopy(group)
    group["pages"], second["pages"] = ["a/0", "a/1"], ["a/2", "a/3"]
    second["start"] = "start"
    plan["groups"].append(second)
    apply_plan(job, template, plan)
    assert shape(job) == [["0", "1"], ["2", "3"]]
    assert job.group_marks["a/2"] == GroupMark("elle", "", True)


def test_edited_value_wins():
    job, template = make_job(["AAAA", "AAAA", "BBBB"])
    plan = plan_of(job, template)
    key = template.variables[0].key
    plan["groups"][0]["values"][key]["value"] = "Z"
    result = apply_plan(job, template, plan)
    assert result.edited_values == 1
    doc = compute_documents(job)[0]
    stored = current_values(job, doc)[key]
    assert stored.value == "Z" and stored.edited and stored.confidence == 1.0
    store_reading(job, doc, "t1", {key: val("AAAA")}, template_revision(template))
    assert current_values(job, doc)[key].value == "Z"


def test_stale_voted_text_is_flagged_with_the_planned_text_as_suggestion():
    job, template = make_job(["AAAA", "AAAA", "BBBB"])
    plan = plan_of(job, template)
    key = template.variables[0].key
    for pid in ("a/0", "a/1"):
        job.page_values[pid][key] = val("CCCC")  # a re-read changed what the vote would say
    result = apply_plan(job, template, plan)
    stored = current_values(job, compute_documents(job)[0])[key]
    assert stored.flagged and not stored.edited and stored.value == ""
    assert stored.suggestion == "AAAA"
    assert result.edited_values == 0


def test_hand_moved_group_whose_vote_becomes_a_tie_is_not_a_staff_value():
    job, template = make_job(["AAAA", "AAAA", "BBBB", "BBBB", "BBBB"])
    key = template.variables[0].key
    for pid in ("a/2", "a/3"):
        job.page_values[pid][key] = val("BBBB", 0.95)
    plan = plan_of(job, template)
    assert [g["pages"] for g in plan["groups"]] == [["a/0", "a/1"], ["a/2", "a/3", "a/4"]]
    plan["groups"][0]["pages"] += ["a/2", "a/3"]  # staff moved two pages, nothing else
    plan["groups"][1]["pages"], plan["groups"][1]["marks"] = ["a/4"], []
    result = apply_plan(job, template, plan)
    stored = current_values(job, compute_documents(job)[0])[key]
    assert stored.flagged and not stored.edited  # 2 against 2: the tie waits in Kontrol
    assert stored.suggestion == "AAAA"
    assert {r.text for r in stored.readings} == {"AAAA", "BBBB"}
    assert result.edited_values == 0
    assert current_values(job, compute_documents(job)[1])[key].value == "BBBB"


def test_existing_manual_cut_is_a_group_start():
    job, template = make_job(["AAAA"] * 4)
    job.manual_cuts.add("a/2")
    plan = plan_of(job, template)
    assert [g["start"] for g in plan["groups"]] == ["start", "manual"]
    apply_plan(job, template, plan)
    assert shape(job) == [["0", "1"], ["2", "3"]]
    assert "a/2" not in job.group_marks


def test_staff_cut_survives_reapply():
    job, template = make_job(["AAAA"] * 4)
    job.add_cut("a/2")
    job.group_marks["a/2"] = GroupMark("elle", "", True)
    job.manual_cuts.discard("a/2")
    plan = plan_of(job, template)
    apply_plan(job, template, plan)
    assert job.group_marks["a/2"] == GroupMark("elle", "", True)
    assert shape(job) == [["0", "1"], ["2", "3"]]


def test_reapply_replaces_machine_marks():
    job, template = make_job(["AAAA", "AAAA", "BBBB", "BBBB"])
    apply_plan(job, template, plan_of(job, template))
    job.page_values["a/2"] = copy.deepcopy(job.page_values["a/0"])
    job.page_values["a/3"] = copy.deepcopy(job.page_values["a/0"])
    apply_plan(job, template, plan_of(job, template))
    assert shape(job) == [["0", "1", "2", "3"]]
    assert not any(m.cut for m in job.group_marks.values())


def test_partial_range_leaves_the_rest():
    job, template = make_job(["AAAA", "AAAA", "BBBB", "BBBB", "CCCC", "CCCC"])
    ids = job.ordered_page_ids()
    plan = build_plan(job, template, ids[2:], {})
    apply_plan(job, template, plan)
    assert shape(job) == [["0", "1"], ["2", "3"], ["4", "5"]]  # the range's start is a cut


def test_range_edge_is_an_uncertain_machine_cut_that_a_later_plan_recomputes():
    job, template = make_job(["AAAA"] * 6)
    ids = job.ordered_page_ids()
    plan = build_plan(job, template, ids[2:], {})
    assert summary_text(plan) == "1 belge, 1 belirsiz kesim"
    result = apply_plan(job, template, plan)
    assert result.uncertain == 1
    assert job.group_marks["a/2"] == GroupMark("aralik", "Aralık burada başlıyor", True)
    assert shape(job) == [["0", "1"], ["2", "3", "4", "5"]]
    apply_plan(job, template, plan_of(job, template))  # one final plan over the whole job
    assert shape(job) == [["0", "1", "2", "3", "4", "5"]]
    assert "a/2" not in job.group_marks


def refusal_cases():
    def format_(plan, job, template):
        plan["format"] = "x"

    def version(plan, job, template):
        plan["version"] = 2

    def other_job(plan, job, template):
        plan["job_id"] = "other"

    def state(plan, job, template):
        job.manual_cuts.add("a/1")

    def gap(plan, job, template):
        plan["groups"][1]["pages"].remove("a/2")

    def overlap(plan, job, template):
        plan["groups"][1]["pages"].insert(0, "a/1")

    def unknown(plan, job, template):
        plan["groups"][1]["pages"][-1] = "zz/9"
        plan["pages"][-1]["page"] = "zz/9"

    def order(plan, job, template):
        plan["groups"][0]["pages"].reverse()

    def filtered(plan, job, template):
        job.apply_filter(["a/0", "a/1"], 2)
        plan["job_state"] = job_state(job)

    def other_template(plan, job, template):
        template.id = "t2"

    def revision(plan, job, template):
        plan["template"]["revision"] = "old"

    def merged_over_cut(plan, job, template):
        job.manual_cuts.add("a/1")
        plan["job_state"] = job_state(job)

    def bad_mark_page(plan, job, template):
        plan["groups"][0]["marks"] = [{"page": "zz/1", "reason": "benzer", "detail": ""}]

    def broken(plan, job, template):
        del plan["groups"][0]["pages"]

    def bad_values(plan, job, template):
        key = template.variables[0].key
        del plan["groups"][0]["values"][key]["voted"]

    def values_not_dict(plan, job, template):
        plan["groups"][0]["values"] = ["x"]

    def deleted_page(plan, job, template):
        job.deleted.add("a/1")
        plan["job_state"] = job_state(job)

    def separator_page(plan, job, template):
        job.pages["a/1"] = dataclasses.replace(job.pages["a/1"], is_separator=True)
        plan["job_state"] = job_state(job)

    return [bad_values, values_not_dict, deleted_page, separator_page,
            format_, version, other_job, state, gap, overlap, unknown, order, filtered,
            other_template, revision, merged_over_cut, bad_mark_page, broken]


@pytest.mark.parametrize("break_it", refusal_cases(), ids=lambda f: f.__name__)
def test_refusals_leave_job_unchanged(break_it):
    job, template = make_job(["AAAA"] * 2 + ["BBBB"] * 2)
    plan = plan_of(job, template)
    # "state": the plan is made, then the job is edited
    break_it(plan, job, template)
    before = json.dumps(job_to_dict(job), sort_keys=True, default=str)
    with pytest.raises(PlanError) as error:
        apply_plan(job, template, plan)
    assert str(error.value).endswith(".") and "\n" not in str(error.value)
    assert json.dumps(job_to_dict(job), sort_keys=True, default=str) == before
    assert not job.group_marks


def test_plan_over_deleted_page_is_fine():
    job, template = make_job(["AAAA", "AAAA", "AAAA", "BBBB"])
    job.deleted.add("a/1")
    plan = plan_of(job, template)
    apply_plan(job, template, plan)
    assert shape(job) == [["0", "2"], ["3"]]


def test_a_variable_blank_on_every_page_is_stored_as_read_and_unreadable():
    from evrakci.pipeline.export import plan_export
    from evrakci.pipeline.review import needs_reading

    job, template = make_job(["AAAA", "AAAA"])
    title = template.variables[1].key
    for pid in job.page_values:
        del job.page_values[pid][title]  # nothing read on any page
    apply_plan(job, template, plan_of(job, template))
    document = compute_documents(job)[0]
    assert current_values(job, document)[title] == VariableValue("", 0.0, None, True, "", ())
    assert not needs_reading(job, document, template)
    checks = plan_export(job, {template.id: template})[0].checks
    assert not any("okunmadı" in check for check in checks)


# -- firm numbers (spec 2026-12-17 section 13.1) ---------------------------------------------------

def test_plan_numbers_firms_by_first_appearance():
    job, template = make_job(["AAAA"] * 2 + ["BBBB"] * 3 + ["AAAA"] * 2)
    plan = plan_of(job, template)
    assert [g["firm"] for g in plan["groups"]] == [1, 2, 1]
    assert [g["start"] for g in plan["groups"]] == ["start", "degisti", "tekrar"]


def test_a_tekrar_start_is_applied_as_a_machine_cut_not_a_staff_one(tmp_path):
    job, template = make_job(["AAAA"] * 2 + ["BBBB"] * 3 + ["AAAA"] * 2)
    apply_plan(job, template, roundtrip(plan_of(job, template), tmp_path))
    assert job.group_marks["a/5"] == GroupMark("tekrar", "Bu firma daha önce de geçti: s. 1",
                                               True)
    assert shape(job) == [["0", "1"], ["2", "3", "4"], ["5", "6"]]


def test_a_document_without_a_firm_gets_a_number_of_its_own():
    job, template = make_job([None, None, None])
    plan = plan_of(job, template)
    assert [g["firm"] for g in plan["groups"]] == [1]


def test_a_plan_without_firm_numbers_still_applies():
    job, template = make_job(["AAAA"] * 2 + ["BBBB"] * 2)
    plan = plan_of(job, template)
    for group in plan["groups"]:
        del group["firm"]
    assert apply_plan(job, template, plan).documents == 2


@pytest.mark.parametrize("firm", ["1", True, 1.5, [1]])
def test_a_firm_number_that_is_not_an_integer_is_refused(firm):
    job, template = make_job(["AAAA"] * 2 + ["BBBB"] * 2)
    plan = plan_of(job, template)
    plan["groups"][1]["firm"] = firm
    with pytest.raises(PlanError, match="firma numarası"):
        apply_plan(job, template, plan)
    assert not job.group_marks


def test_plan_variables_show_the_firm_name_role():
    job, template = make_job(["AAAA"])
    template.set_firm_name("Ünvan", True)
    plan = plan_of(job, template)
    title = template.variables[1].key
    assert plan["variables"][title] == {"name": "Ünvan", "group_key": False, "firm_name": True}
