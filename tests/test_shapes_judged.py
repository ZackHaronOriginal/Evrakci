"""Shapes are not in the template revision (spec 2026-12-17 section 5.2): stored values are
judged again by the shapes as they are now, wherever they are shown, voted or exported."""

from fakes import job_from_kinds
from PIL import Image

from evrakci.pipeline.cuts import compute_documents, current_values
from evrakci.pipeline.export import plan_export
from evrakci.pipeline.ocr.engine import Reading
from evrakci.pipeline.review import store_reading
from evrakci.pipeline.runs import document_vote, vote
from evrakci.pipeline.select import guven_findings
from evrakci.pipeline.templates.model import Section, Template, template_revision
from evrakci.pipeline.templates.read import read_document
from evrakci.pipeline.templates.shapes import judge_value
from evrakci.pipeline.templates.values import SectionReading, VariableValue, value_level
from evrakci.ui.degerler_model import build_rows, confirm

A4 = (2480, 3508)
BOX = (10.0, 10.0, 50.0, 20.0)
SICIL = "Sicil"


def px(mm):
    return round(mm / 25.4 * 300)


SIZE = (px(50) - px(10), px(20) - px(10))


class Engine:
    name = "fake"

    def __init__(self, text, confidence=0.95):
        self.answer = (text, confidence)

    def available(self):
        return None

    def read_region(self, image):
        return Reading(*self.answer) if image.size == SIZE else Reading("", 0.0)


def blank(_index):
    return Image.new("L", A4, 255)


def make_template():
    t = Template(id="t1", name="Deneme")
    t.add_variable(SICIL)
    t.add_section(SICIL, Section(1, BOX))
    t.set_pattern("{Sicil}")
    return t


def read_job(template, text="12O4"):
    job = job_from_kinds({"a": "p"})
    job.apply_template(["a/0"], template.id)
    [document] = compute_documents(job)
    values = read_document(template, 1, blank, Engine(text))
    store_reading(job, document, template.id, values, template_revision(template))
    return job, document


def test_adding_a_shape_after_reading_flags_the_stored_value_and_export_reports_it():
    template = make_template()
    job, document = read_job(template)
    revision = template_revision(template)
    [item] = plan_export(job, {"t1": template})
    assert item.checks == [] and item.name == "12O4"

    template.add_shape(SICIL, "####")
    assert template_revision(template) == revision  # no re-read is asked for
    key = template.variables[0].key
    value = current_values(job, document, template)[key]
    assert value.flagged and value.suggestion == "1204"  # one confused character fixed
    assert value.readings[0].problem == "Biçime uymuyor: ####"
    assert not job.values[document.page_ids[0]][key].flagged  # the stored value is untouched
    [item] = plan_export(job, {"t1": template})
    assert "okunamadı: Sicil" in item.checks and item.values == {SICIL: ""}
    assert item.name == "belge_001"
    [row] = build_rows(job, [document], {"t1": template})
    assert row.cells[0].level == "kontrol"
    [finding] = guven_findings(job, {"t1": template})
    assert finding.counts.get("kontrol") == 1

    template.remove_shape(SICIL, 0)
    [item] = plan_export(job, {"t1": template})
    assert item.checks == [] and item.name == "12O4"
    assert not current_values(job, document, template)[key].flagged


def test_removing_the_shape_a_reading_failed_clears_the_flag():
    template = make_template()
    template.add_shape(SICIL, "@@")
    job, document = read_job(template, "1234")
    key = template.variables[0].key
    assert current_values(job, document, template)[key].flagged
    assert "okunamadı: Sicil" in plan_export(job, {"t1": template})[0].checks

    template.remove_shape(SICIL, 0)
    value = current_values(job, document, template)[key]
    assert not value.flagged and value.value == "1234" and value.confidence == 0.95
    assert value.readings[0].problem is None
    assert plan_export(job, {"t1": template})[0].checks == []

    template.add_shape(SICIL, "###")  # other shapes: the problem names them
    value = current_values(job, document, template)[key]
    assert value.flagged and value.readings[0].problem == "Biçime uymuyor: ###"


def test_an_edited_value_is_never_judged_again():
    template = make_template()
    template.add_shape(SICIL, "####")
    edited = VariableValue("abc", 1.0, None, False, edited=True)
    assert judge_value(template, template.variables[0], edited) is edited


def test_confirm_in_values_acts_on_the_judged_value():
    template = make_template()
    job, document = read_job(template)
    template.add_shape(SICIL, "####")
    key = template.variables[0].key
    assert confirm(job, document, key, template)
    stored = job.values[document.page_ids[0]][key]
    assert stored.value == "1204" and stored.edited  # the suggestion was accepted


def _page(text, confidence=0.9, problem=None, flagged=False):
    reading = SectionReading(0, text, confidence, problem)
    if flagged:
        return VariableValue("", 0.0, None, True, text, (reading,))
    return VariableValue(text, confidence, 0, False, "", (reading,))


def test_vote_judges_page_values_by_the_shapes_as_they_are_now():
    template = make_template()
    key = template.variables[0].key
    misfit = _page("1234", 0.9, "Biçime uymuyor: @@", flagged=True)
    pages = [{key: misfit}, {key: misfit}]
    outcome = vote(template, pages)[key]  # the shape is gone: both pages are trusted
    assert not outcome.value.flagged and outcome.value.value == "1234"
    assert (outcome.support, outcome.of) == (2, 2)

    template.add_shape(SICIL, "@@@@")
    pages = [{key: _page("1234")}, {key: _page("1234")}]
    outcome = vote(template, pages)[key]
    assert outcome.value.flagged and outcome.value.suggestion == "1234"


def test_a_voted_misfit_is_trusted_once_the_shape_is_removed():
    template = make_template()
    template.add_shape(SICIL, "@@@@")
    key = template.variables[0].key
    job = job_from_kinds({"a": "pp"})
    job.apply_template(["a/0", "a/1"], "t1")
    [document] = compute_documents(job)
    for pid in document.page_ids:
        job.page_values[pid] = {key: _page("1234")}
    voted = vote(template, [job.page_values[p] for p in document.page_ids])[key].value
    assert voted.flagged
    store_reading(job, document, "t1", {key: voted}, template_revision(template))
    assert "okunamadı: Sicil" in plan_export(job, {"t1": template})[0].checks

    template.remove_shape(SICIL, 0)
    value = current_values(job, document, template)[key]
    assert not value.flagged and value.value == "1234"
    assert plan_export(job, {"t1": template})[0].checks == []
    assert document_vote(job, template, document)[key].support == 2


def test_shapes_judge_the_value_after_suffix_removal():
    template = make_template()
    template.add_suffix("ŞUBESİ")
    template.set_strip_suffixes(SICIL, True)
    template.add_shape(SICIL, "####")
    values = read_document(template, 1, blank, Engine("1234 ŞUBESİ"))
    value = values[template.variables[0].key]
    assert not value.flagged and value.value == "1234"
    assert value_level(judge_value(template, template.variables[0], value)) == "emin"


# -- re-review N1: judging is idempotent and an edit writes back only its own field ---------------

AD = "Ad"


def probe_template(shape="@@@"):
    t = Template(id="t1", name="Deneme")
    t.add_variable(AD)
    t.add_variable(SICIL)
    t.add_section(SICIL, Section(1, BOX))
    t.add_section(SICIL, Section(1, (10.0, 10.0, 110.0, 20.0)))
    t.add_shape(SICIL, shape)
    t.set_pattern("{Sicil}")
    return t


def probe_values(template):
    """Read while the shape was ###: section 0 "ABC" failed it, section 1 "123" won."""
    ad, sicil = (v.key for v in template.variables)
    return {
        ad: VariableValue("Örnek", 0.95, 0, False, "", (SectionReading(0, "Örnek", 0.95),)),
        sicil: VariableValue("123", 0.95, 1, False, "", (
            SectionReading(0, "ABC", 0.95, "Biçime uymuyor: ###"),
            SectionReading(1, "123", 0.95))),
    }


def _cases():
    template = probe_template()
    sicil = template.variables[1]
    yield template, sicil, probe_values(template)[sicil.key]
    yield template, sicil, VariableValue("12O", 0.95, 0, False, "",
                                         (SectionReading(0, "12O", 0.95),))  # flagged now
    yield template, sicil, VariableValue("", 0.0, None, True, "x", (
        SectionReading(0, "xyz", 0.95, "Biçime uymuyor: ###"),))  # trusted now
    yield template, sicil, VariableValue("", 0.0, None, True, "1", (
        SectionReading(0, "1", 0.95, "Biçime uymuyor: #"),))  # renamed problem
    plain = make_template()
    plain.add_shape(SICIL, "####")
    yield plain, plain.variables[0], VariableValue("12O4", 0.95, 0, False, "",
                                                    (SectionReading(0, "12O4", 0.95),))


def test_judging_twice_is_judging_once():
    for template, variable, value in _cases():
        once = judge_value(template, variable, value)
        assert judge_value(template, variable, once) == once


def test_the_probe_is_judged_as_a_new_read_would_choose():
    template = probe_template()
    sicil = template.variables[1]
    value = judge_value(template, sicil, probe_values(template)[sicil.key])
    assert not value.flagged and value.value == "ABC" and value.section == 0


def _probe_job(template):
    job = job_from_kinds({"a": "p"})
    job.apply_template(["a/0"], template.id)
    [document] = compute_documents(job)
    store_reading(job, document, template.id, probe_values(template),
                  template_revision(template))
    return job, document


def test_onayla_on_one_field_leaves_the_others_as_they_were():
    for shape in ("@@@", "#"):  # trusted again, or flagged now
        template = probe_template(shape)
        ad, sicil = (v.key for v in template.variables)
        job, document = _probe_job(template)
        stored = job.values[document.page_ids[0]][sicil]
        shown = current_values(job, document, template)[sicil]
        checks = plan_export(job, {"t1": template})[0].checks
        name = plan_export(job, {"t1": template})[0].name
        assert confirm(job, document, ad, template)
        assert job.values[document.page_ids[0]][sicil] == stored  # never written back
        assert current_values(job, document, template)[sicil] == shown
        [item] = plan_export(job, {"t1": template})
        assert item.checks == checks and item.name == name
        assert job.values[document.page_ids[0]][ad].edited


def test_is_deger_on_one_field_leaves_the_others_as_they_were(tmp_path, capsys):
    from fakes import make_pdf, text_page

    from evrakci.cli import main
    from evrakci.pipeline.store import JobStore
    from evrakci.pipeline.templates.store import TemplateStore

    jobs, root = tmp_path / "isler", tmp_path / "sablonlar"
    templates = TemplateStore(root)
    template = probe_template("#")
    template.id = templates.create("Deneme").id
    templates.save(template)
    store = JobStore(jobs)
    job = store.create_job("İş", [make_pdf(tmp_path / "t.pdf", [text_page()])])
    job.apply_template(job.ordered_page_ids(), template.id)
    [document] = compute_documents(job)
    store_reading(job, document, template.id, probe_values(template),
                  template_revision(template))
    store.save(job)
    sicil = template.variables[1].key
    before = store.load(job.id).values[document.page_ids[0]][sicil]
    checks = plan_export(job, {template.id: template})[0].checks
    assert "okunamadı: Sicil" in checks
    assert main(["--kok", str(jobs), "--sablon-kok", str(root), "is", "deger", job.id, "1",
                 AD, "Yeni"]) == 0
    after = store.load(job.id)
    assert after.values[document.page_ids[0]][sicil] == before
    assert plan_export(after, {template.id: template})[0].checks == checks
