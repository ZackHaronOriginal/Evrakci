import pypdfium2 as pdfium
import pytest
from fakes import job_from_kinds
from PIL import Image

from evrakci.pipeline.cuts import compute_documents
from evrakci.pipeline.job import GroupMark
from evrakci.pipeline.ocr.engine import EngineUnavailable, Reading
from evrakci.pipeline.runs import (
    Group,
    ReadResult,
    compare_key,
    distance,
    document_vote,
    failed_text,
    propose_groups,
    read_pages,
    vote,
)
from evrakci.pipeline.templates.model import Section, Template, template_revision
from evrakci.pipeline.templates.values import SectionReading, VariableValue


def make_template(keys=("VKN",), extra=("Ünvan",)):
    template = Template("t1", "Deneme")
    for name in keys:
        template.add_variable(name)
        template.set_group_key(name, True)
    for name in extra:
        template.add_variable(name)
    return template


def val(text, flagged=False, confidence=0.9, suggestion=""):
    if flagged:
        return VariableValue("", 0.0, None, True, suggestion or text,
                             (SectionReading(0, text, confidence),))
    return VariableValue(text, confidence, 0, False, "", (SectionReading(0, text, confidence),))


def job_with(texts, template, kinds=None, extra_keys=None):
    """texts: one entry per page; a str (first key), None (unreadable) or a list per key."""
    job = job_from_kinds({"a": kinds or "p" * len(texts)})
    keys = [v.key for v in template.group_keys()]
    for pid, text in zip(job.ordered_page_ids(), texts, strict=True):
        if text is None:
            continue
        parts = [text] if isinstance(text, str) else text
        job.page_values[pid] = {
            key: val(part) for key, part in zip(keys, parts, strict=False) if part is not None
        }
    return job


def groups_of(job, template):
    ids = job.ordered_page_ids()
    return propose_groups(job, template, ids)


def shape(groups):
    return [[p.split("/")[1] for p in g.page_ids] for g in groups]


# compare keys

def test_compare_key_basic():
    assert compare_key("Örnek Ltd. Şti.", []) == "ÖRNEKLTDŞTİ"


def test_compare_key_turkish_case():
    assert compare_key("istanbul", []) == compare_key("İSTANBUL", [])
    assert compare_key("ıspanak", []) == compare_key("ISPANAK", [])


def test_compare_key_equivalent():
    eq = [("LİMİTED ŞİRKETİ", "LTD. ŞTİ.")]
    assert compare_key("X Limited Şirketi", eq) == compare_key("X LTD ŞTİ", eq)


def test_compare_key_label_equivalent():
    eq = [("VERGİ NO:", "")]
    assert compare_key("Vergi No: 123", eq) == "123"


def test_compare_key_longest_find_first():
    eq = [("A", "X"), ("AB", "Y")]
    assert compare_key("AB", eq) == "Y"


def test_distance():
    assert distance("ABC", "ABC") == 0
    assert distance("ABC", "ABD") == 1
    assert distance("ABC", "AC") == 1


# grouping

def test_aaabbb_two_groups():
    template = make_template()
    groups = groups_of(job_with(["AAA"] * 3 + ["BBB"] * 3, template), template)
    assert shape(groups) == [["0", "1", "2"], ["3", "4", "5"]]
    assert groups[0].start == "start"
    assert groups[1].start == "degisti"
    mark = groups[1].marks["a/3"]
    assert mark == GroupMark("degisti", "VKN: AAA / BBB", True)


def test_unreadable_page_stays_with_okunamadi():
    template = make_template()
    groups = groups_of(job_with(["AAA", "AAA", "AAA", None, "BBB", "BBB"], template), template)
    assert shape(groups) == [["0", "1", "2", "3"], ["4", "5"]]
    assert groups[0].marks["a/3"].reason == "okunamadi"
    assert not groups[0].marks["a/3"].cut


def test_flagged_value_between_two_pages_of_its_firm_is_no_guess():
    template = make_template()
    job = job_with(["AAA", "AAA", "AAA"], template)
    key = template.group_keys()[0].key
    job.page_values["a/1"][key] = val("AAX", flagged=True)
    groups = groups_of(job, template)
    assert shape(groups) == [["0", "1", "2"]]
    assert "a/1" not in groups[0].marks


def test_single_trusted_other_key_is_cut_around_and_flagged_karisik():
    # Spec 2026-12-17 section 13.1: a trusted key of another firm between two pages of one firm
    # is cut around (both cuts karisik), never folded silently into the firm (was tek_sayfa).
    template = make_template()
    groups = groups_of(job_with(["AAA", "AAA", "AAA", "BBB", "AAA", "AAA"], template), template)
    assert shape(groups) == [["0", "1", "2"], ["3"], ["4", "5"]]
    detail = "AAA firmasının sayfaları arasında BBB firmasının anahtarı var"
    assert groups[1].marks["a/3"] == GroupMark("karisik", detail, True)
    assert groups[2].marks["a/4"] == GroupMark("karisik", detail, True)
    assert [g.start for g in groups] == ["start", "karisik", "karisik"]
    assert [g.firm for g in groups] == [1, 2, 1]


def test_one_page_group_at_the_end_is_not_folded():
    template = make_template()
    groups = groups_of(job_with(["AAA", "AAA", "BBB"], template), template)
    assert shape(groups) == [["0", "1"], ["2"]]


def test_within_tolerance_stays_with_benzer():
    template = make_template()
    groups = groups_of(job_with(["AAAA", "AAAA", "AAAA", "AAAB"], template), template)
    assert shape(groups) == [["0", "1", "2", "3"]]
    assert groups[0].marks["a/3"].reason == "benzer"
    assert not groups[0].marks["a/3"].cut


def test_beyond_tolerance_zero_cuts_on_one_char():
    template = make_template()
    template.set_group_tolerance(0)
    groups = groups_of(job_with(["AAAA", "AAAA", "AAAB", "AAAB"], template), template)
    assert shape(groups) == [["0", "1"], ["2", "3"]]


def test_mixed_keys_cut_karisik():
    template = make_template(keys=("VKN", "Sicil"), extra=())
    texts = [["111", "900"]] * 3 + [["111", "555"]] * 3
    groups = groups_of(job_with(texts, template), template)
    assert shape(groups) == [["0", "1", "2"], ["3", "4", "5"]]
    assert groups[1].start == "karisik"
    assert groups[1].marks["a/3"].reason == "karisik" and groups[1].marks["a/3"].cut


def test_both_keys_change_is_degisti():
    template = make_template(keys=("VKN", "Sicil"), extra=())
    texts = [["111", "900"]] * 2 + [["222", "555"]] * 2
    groups = groups_of(job_with(texts, template), template)
    assert groups[1].start == "degisti"


def test_changed_key_with_unreadable_rest_is_degisti():
    template = make_template(keys=("VKN", "Sicil"), extra=())
    texts = [["111", "900"]] * 2 + [["222", None]] * 2
    groups = groups_of(job_with(texts, template), template)
    assert groups[1].start == "degisti"


def test_qr_boundary_is_kept_with_its_kind():
    template = make_template()
    job = job_with(["AAA", "AAA", None, "AAA", "AAA"], template, kinds="ppqpp")
    groups = groups_of(job, template)
    assert shape(groups) == [["0", "1"], ["3", "4"]]
    assert [g.start for g in groups] == ["start", "qr"]


def test_manual_cut_is_hard_boundary_and_same_value_does_not_merge():
    template = make_template()
    job = job_with(["AAA"] * 4, template)
    job.add_cut("a/2")
    groups = groups_of(job, template)
    assert shape(groups) == [["0", "1"], ["2", "3"]]
    assert groups[1].start == "manual"


def test_first_page_unreadable_no_cut_no_crash():
    template = make_template()
    groups = groups_of(job_with([None, "AAA", "AAA"], template), template)
    assert shape(groups) == [["0", "1", "2"]]
    assert "a/0" not in groups[0].marks


def test_page_without_entry_counts_as_unreadable():
    template = make_template()
    job = job_with(["AAA", "AAA", None], template)
    groups = groups_of(job, template)
    assert shape(groups) == [["0", "1", "2"]]
    assert groups[0].marks["a/2"].reason == "okunamadi"


def test_tek_sayfa_not_folded_across_hard_boundary():
    template = make_template()
    job = job_with(["AAA", "AAA", "BBB", "AAA", "AAA"], template)
    job.add_cut("a/3")
    groups = groups_of(job, template)
    assert shape(groups) == [["0", "1"], ["2"], ["3", "4"]]


def test_leading_value_is_most_common():
    template = make_template()
    texts = ["AAAA", "AAAB", "AAAB", "AAAB", "AAAA"]
    groups = groups_of(job_with(texts, template), template)
    assert shape(groups) == [["0", "1", "2", "3", "4"]]
    assert groups[0].marks["a/1"].reason == "benzer"
    assert "a/4" in groups[0].marks  # AAAA vs leading AAAB


def test_group_is_frozen_dataclass():
    g = Group(("a/0",), "start", {})
    assert g.page_ids == ("a/0",)


# vote

def test_vote_majority():
    template = make_template(keys=(), extra=("No",))
    key = template.variables[0].key
    result = vote(template, [{key: val("123")}, {key: val("123")}, {key: val("128")}])
    v = result[key]
    assert v.value.value == "123" and not v.value.flagged
    assert (v.support, v.of) == (2, 3)
    assert {r.text for r in v.value.readings} == {"123", "128"}
    assert v.value.confidence == 0.9


def test_vote_tie_is_flagged():
    template = make_template(keys=(), extra=("No",))
    key = template.variables[0].key
    v = vote(template, [{key: val("1")}, {key: val("2")}])[key]
    assert v.value.flagged and v.value.value == ""
    assert v.value.suggestion in ("1", "2")


def test_vote_all_flagged_suggests_best_text():
    template = make_template(keys=(), extra=("No",))
    key = template.variables[0].key
    v = vote(template, [{key: val("12", flagged=True, confidence=0.3)},
                        {key: val("13", flagged=True, confidence=0.5)}])[key]
    assert v.value.flagged and v.value.suggestion == "13"
    assert (v.support, v.of) == (0, 2)


def test_vote_most_frequent_spelling_wins():
    template = make_template(keys=(), extra=("Ünvan",))
    key = template.variables[0].key
    pages = [{key: val("Örnek Ltd.")}, {key: val("ÖRNEK LTD")}, {key: val("ÖRNEK LTD")}]
    v = vote(template, pages)[key]
    assert v.value.value == "ÖRNEK LTD" and v.support == 3


def test_vote_uses_equivalents_and_skips_missing():
    template = make_template(keys=(), extra=("No",))
    template.add_equivalent("VERGİ NO:", "")
    key = template.variables[0].key
    v = vote(template, [{key: val("Vergi No: 5")}, {key: val("5")}, {}])[key]
    assert (v.support, v.of) == (2, 2) and not v.value.flagged


# read_pages

class FakeEngine:
    def __init__(self):
        self.calls = 0

    def available(self):
        return None

    def read_region(self, image):
        self.calls += 1
        return Reading("Metin", 0.95)


def reading_template():
    template = make_template(keys=("VKN",), extra=())
    template.add_section("VKN", Section(1, (0, 0, 50, 20)))
    return template


def blank(pid):
    return Image.new("L", (800, 1100), 255)


def test_read_pages_reads_and_stores():
    template = reading_template()
    job = job_from_kinds({"a": "ppp"})
    engine = FakeEngine()
    seen = []
    result = read_pages(job, template, job.ordered_page_ids(), blank, engine,
                        progress=lambda d, t: seen.append((d, t)))
    assert result == ReadResult(3, {}) and engine.calls == 3
    assert job.page_value_sources["a/0"] == (template.id, template_revision(template))
    assert job.page_values["a/1"][template.variables[0].key].value == "Metin"
    assert seen[-1] == (3, 3)


def test_read_pages_second_call_reads_nothing():
    template = reading_template()
    job = job_from_kinds({"a": "pp"})
    engine = FakeEngine()
    read_pages(job, template, job.ordered_page_ids(), blank, engine)
    assert read_pages(job, template, job.ordered_page_ids(), blank, engine).read == 0
    assert engine.calls == 2


def test_read_pages_rereads_after_revision_change():
    template = reading_template()
    job = job_from_kinds({"a": "pp"})
    engine = FakeEngine()
    read_pages(job, template, job.ordered_page_ids(), blank, engine)
    template.add_section("VKN", Section(1, (0, 30, 50, 50)))
    assert read_pages(job, template, job.ordered_page_ids(), blank, engine).read == 2


def test_read_pages_should_stop():
    template = reading_template()
    job = job_from_kinds({"a": "pppp"})
    engine = FakeEngine()
    result = read_pages(job, template, job.ordered_page_ids(), blank, engine,
                        should_stop=lambda: engine.calls >= 2)
    assert result.read == 2 and "a/2" not in job.page_values


@pytest.mark.parametrize("error", [OSError("disk"), pdfium.PdfiumError("bozuk"),
                                   EngineUnavailable("Tesseract hata verdi")])
def test_read_pages_a_bad_page_is_stored_unreadable_and_retried_next_run(error):
    template = reading_template()
    template.add_variable("Not")  # a variable without a box: nothing to read for it
    job = job_from_kinds({"a": "ppp"})
    engine = FakeEngine()

    def image(pid):
        if pid == "a/1" and engine.calls < 5:
            raise error
        return blank(pid)

    result = read_pages(job, template, job.ordered_page_ids(), image, engine)
    assert result.read == 2 and list(result.failed) == ["a/1"]
    assert str(error) in result.failed["a/1"]
    key, note = (v.key for v in template.variables)
    value = job.page_values["a/1"][key]
    assert value.flagged and not value.value
    assert value.readings == (SectionReading(0, "", 0.0, result.failed["a/1"]),)
    assert job.page_values["a/1"][note] == VariableValue("", 0.0, None, True, "", ())
    assert "a/1" not in job.page_value_sources and "a/2" in job.page_value_sources
    engine.calls = 5
    assert read_pages(job, template, job.ordered_page_ids(), image, engine) == ReadResult(1, {})
    assert job.page_values["a/1"][key].value == "Metin"


def test_failed_text_lists_the_positions():
    job = job_from_kinds({"a": "pppp"})
    assert failed_text(job, {}) == ""
    assert failed_text(job, {"a/3": "x", "a/1": "y"}) == "2 sayfa okunamadı: sayfa 2, 4"


# staff decisions and old machine marks

def test_old_machine_mark_is_not_a_boundary():
    template = make_template()
    job = job_with(["AAA"] * 4, template)
    job.group_marks["a/2"] = GroupMark("degisti", "VKN: AAA / BBB", True)
    job.group_marks["a/3"] = GroupMark("benzer", "", False)
    groups = groups_of(job, template)
    assert shape(groups) == [["0", "1", "2", "3"]]
    assert groups[0].marks == {}


def test_elle_mark_is_a_hard_boundary():
    template = make_template()
    job = job_with(["AAA"] * 4, template)
    job.group_marks["a/2"] = GroupMark("elle", "", True)
    groups = groups_of(job, template)
    assert shape(groups) == [["0", "1"], ["2", "3"]]
    assert groups[1].start == "elle"


def test_kaldirildi_page_never_cuts():
    template = make_template()
    job = job_with(["AAA", "AAA", "BBB"], template)
    job.group_marks["a/2"] = GroupMark("kaldirildi", "x", False)
    groups = groups_of(job, template)
    assert shape(groups) == [["0", "1", "2"]]
    assert groups[0].marks["a/2"] == GroupMark("kaldirildi", "x", False)


def test_vote_empty_comparison_key_never_wins():
    template = make_template(keys=(), extra=("No",))
    template.add_equivalent("VERGİ NO:", "")
    key = template.variables[0].key
    pages = [{key: val("VERGİ NO:")}, {key: val("Vergi No:")}, {key: val("123")}]
    v = vote(template, pages)[key]
    assert v.value.value == "123" and not v.value.flagged
    assert (v.support, v.of) == (1, 3)


def test_vote_only_empty_key_readings_is_flagged_suggestion():
    template = make_template(keys=(), extra=("No",))
    template.add_equivalent("VERGİ NO:", "")
    key = template.variables[0].key
    v = vote(template, [{key: val("VERGİ NO:")}])[key]
    assert v.value.flagged and v.value.suggestion == "VERGİ NO:" and v.support == 0


# document_vote (the Değerler vote line)

def test_document_vote_counts_support_and_other_readings():
    template = make_template()
    job = job_with(["127", "127", "128", "127"], template)
    doc = compute_documents(job)[0]
    lines = document_vote(job, template, doc)
    line = lines[template.group_keys()[0].key]
    assert (line.support, line.of) == (3, 4)
    assert line.others == (("128", 1),)


def test_document_vote_is_none_without_page_values():
    template = make_template()
    job = job_with([None, None], template)
    assert document_vote(job, template, compute_documents(job)[0]) is None


def test_document_vote_ignores_equivalent_spellings_as_others():
    template = make_template()
    job = job_with(["Örnek Ltd", "örnek ltd", "Başka"], template)
    line = document_vote(job, template, compute_documents(job)[0])[template.group_keys()[0].key]
    assert line.support == 2 and line.others == (("Başka", 1),)


def test_range_starting_mid_document_starts_with_aralik():
    template = make_template()
    job = job_with(["AAA"] * 5, template)
    groups = propose_groups(job, template, job.ordered_page_ids()[2:])
    assert shape(groups) == [["2", "3", "4"]]
    assert groups[0].start == "aralik"
    assert groups[0].marks["a/2"] == GroupMark("aralik", "Aralık burada başlıyor", True)


def test_range_starting_at_a_document_start_has_no_aralik():
    template = make_template()
    job = job_with(["AAA"] * 4, template)
    job.add_cut("a/2")
    groups = propose_groups(job, template, job.ordered_page_ids()[2:])
    assert groups[0].start == "manual" and "a/2" not in groups[0].marks


# -- shared label lists: the same revision when reading and when comparing --------------------

class LabelFakeEngine(FakeEngine):
    def read_page(self, image):
        from evrakci.pipeline.ocr.engine import Word

        return [Word("Şube", (100, 100, 300, 140), 0.9)]


def shared_template(tmp_path, variants=("Şube",)):
    from evrakci.pipeline.templates.label_lists import LabelListStore
    from evrakci.pipeline.templates.model import Anchor

    lists = LabelListStore(tmp_path)
    lists.create("Ortak", "", list(variants))
    template = make_template(keys=("VKN",), extra=())
    template.add_section("VKN", Section(
        1, (0, 0, 210, 297), anchor=Anchor([], "Ortak", (1.0, -1.0, 80.0, 6.0))))
    return template, lists


def test_read_pages_stores_the_revision_computed_with_the_lists(tmp_path):
    template, lists = shared_template(tmp_path)
    job = job_from_kinds({"a": "pp"})
    engine = LabelFakeEngine()
    read_pages(job, template, job.ordered_page_ids(), blank, engine, lists=lists)
    assert job.page_value_sources["a/0"] == (template.id, template_revision(template, lists))
    assert job.page_values["a/0"][template.variables[0].key].value == "Metin"
    # the same lists: nothing is stale; edited list contents: every page is read again
    assert read_pages(job, template, job.ordered_page_ids(), blank, engine, lists=lists).read == 0
    lists.add("Ortak", "Birim")
    assert read_pages(job, template, job.ordered_page_ids(), blank, engine, lists=lists).read == 2


def test_plan_and_review_use_the_same_revision(tmp_path):
    from evrakci.pipeline.plan import PlanError, apply_plan, build_plan
    from evrakci.pipeline.review import needs_reading

    template, lists = shared_template(tmp_path)
    job = job_from_kinds({"a": "pp"})
    ids = job.ordered_page_ids()
    read_pages(job, template, ids, blank, LabelFakeEngine(), lists=lists)
    plan = build_plan(job, template, ids, {}, lists)
    assert plan["template"]["revision"] == template_revision(template, lists)
    assert plan["template"]["revision"] != template_revision(template)
    apply_plan(job, template, plan, lists)  # accepted: same lists, same revision
    document = compute_documents(job)[0]
    assert not needs_reading(job, document, template, lists)
    assert needs_reading(job, document, template)  # without the lists the revision differs
    lists.add("Ortak", "Birim")
    with pytest.raises(PlanError):
        apply_plan(job, template, plan, lists)
    assert needs_reading(job, document, template, lists)


def test_export_checks_resolve_lists_through_the_template_map(tmp_path):
    from evrakci.pipeline.export import plan_export
    from evrakci.pipeline.plan import apply_plan, build_plan
    from evrakci.pipeline.templates.label_lists import TemplateMap

    template, lists = shared_template(tmp_path)
    job = job_from_kinds({"a": "pp"})
    ids = job.ordered_page_ids()
    read_pages(job, template, ids, blank, LabelFakeEngine(), lists=lists)
    apply_plan(job, template, build_plan(job, template, ids, {}, lists), lists)
    same = TemplateMap({template.id: template}, lists)
    assert not any("şablon değişti" in c for i in plan_export(job, same) for c in i.checks)
    lists.add("Ortak", "Birim")
    assert any("şablon değişti" in c for i in plan_export(job, same.copy()) for c in i.checks)
