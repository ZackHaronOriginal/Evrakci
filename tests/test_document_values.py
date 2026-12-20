"""A document's values from the readings of its pages, and its file name (names are made up)."""

from test_runs_firms import ESKI, SICIL, VKN, YENI, job_with, make_template, val

from evrakci.pipeline.cuts import compute_documents, record_values
from evrakci.pipeline.export import plan_export
from evrakci.pipeline.mentions import has_legal_form, name_base, name_end
from evrakci.pipeline.runs import vote, voted_values
from evrakci.pipeline.templates.model import template_revision

ALFA = "ALFAKENT ÖRNEK GIDA TEKSTİL SANAYİ VE TİCARET LİMİTED ŞİRKETİ"


def test_a_firm_name_ends_at_its_legal_form_and_branch():
    assert name_end(ALFA + " Adresi: ÖRNEK KÖYÜ YOLU 4.KM") == ALFA
    assert name_end(ALFA + " ÖRNEKKÖY ŞUBESİ Adres") == ALFA + " ÖRNEKKÖY ŞUBESİ"
    assert name_end("BETASU DENEME A.Ş. MERKEZ") == "BETASU DENEME A.Ş."
    assert name_end("GAMA ÖRNEK") == "GAMA ÖRNEK" and not has_legal_form("GAMA ÖRNEK")
    assert has_legal_form("ALFAKENT ÖRNEK LTD. ŞTİ.")


def test_the_base_of_a_firm_name_leaves_out_its_legal_form_and_branch():
    assert name_base(ALFA + " ÖRNEKKÖY ŞUBESİ") == "ALFAKENT ÖRNEK GIDA TEKSTİL SANAYİ VE TİCARET"
    assert name_base("ALFAKENT ÖRNEK LTD. ŞTİ.") == "ALFAKENT ÖRNEK"
    assert name_base("BETASU DENEME ANONİM ŞİRKETİ") == "BETASU DENEME"
    assert name_base("BETASU DENEME A.Ş.") == "BETASU DENEME"
    assert name_base("ALFAKENT ÖRNEK LİMİYED ŞİRKETİ") == "ALFAKENT ÖRNEK"  # misread
    assert name_base("GAMA ÖRNEK") == "GAMA ÖRNEK"
    assert name_base("LİMİTED ŞİRKETİ") == "LİMİTED ŞİRKETİ"  # nothing before it


def test_a_long_name_read_a_little_differently_beats_a_short_word_read_twice():
    template = make_template()
    pages = [{YENI: ALFA}, {YENI: ALFA.replace("GIDA", "GİDA")},
             {YENI: ALFA.replace("TEKSTİL", "TEKSTIL") + " Adresi: ÖRNEK KÖYÜ"},
             {YENI: ALFA[:40]}, {YENI: "Tescili"}, {YENI: "Tescili"}]
    job = job_with(template, pages)
    outcome = vote(template, list(job.page_values.values()))[template.variable(YENI).key]
    assert outcome.value.value == ALFA and not outcome.value.flagged
    assert outcome.support == 4


def test_two_names_on_as_many_pages_are_left_to_staff():
    template = make_template()
    beta = "BETASU DENEME NAKLİYAT ANONİM ŞİRKETİ"
    job = job_with(template, [{YENI: ALFA}, {YENI: beta}])
    outcome = vote(template, list(job.page_values.values()))[template.variable(YENI).key]
    assert outcome.value.flagged and outcome.value.suggestion in (ALFA, beta)


def test_an_unsure_reading_of_the_same_number_backs_a_sure_one():
    template = make_template()
    job = job_with(template, [{VKN: "5550001111"}, {VKN: "5550001199"},
                              {VKN: val("5550001111", 0.4, flagged=True)}])
    outcome = vote(template, list(job.page_values.values()))[template.variable(VKN).key]
    assert outcome.value.value == "5550001111" and outcome.support == 2
    # an unsure reading alone never wins
    job = job_with(template, [{VKN: "5550001199"}, {VKN: val("5550001111", 0.4, flagged=True)}])
    outcome = vote(template, list(job.page_values.values()))[template.variable(VKN).key]
    assert outcome.value.value == "5550001199"


def _read_by_pages(template, pages):
    job = job_with(template, pages)
    source = (template.id, template_revision(template))
    for pid in job.page_values:
        job.page_value_sources[pid] = source
    job.apply_template(job.ordered_page_ids(), template.id)
    return job


def test_a_document_read_page_by_page_takes_the_vote_of_its_pages():
    """Its name and numbers may stand on any page, not on the first: a cover letter."""
    template = make_template()
    job = _read_by_pages(template, [{}, {SICIL: "4567", YENI: ALFA}, {SICIL: "4567"}])
    [document] = compute_documents(job)
    values = voted_values(job, template, document)
    assert values[template.variable(SICIL).key].value == "4567"
    assert values[template.variable(YENI).key].value == ALFA
    assert values[template.variable(ESKI).key].flagged  # nothing read: flagged and empty
    # pages read with another version of the template: read the document as a whole
    job.page_value_sources = {pid: (template.id, "old") for pid in job.page_value_sources}
    assert voted_values(job, template, document) is None


def test_the_file_name_leaves_the_legal_form_out_when_asked_and_an_absent_value_is_no_check():
    template = make_template()
    template.set_pattern("{Sicil} - {Yeni ünvan}")
    job = _read_by_pages(template, [{SICIL: "4567", YENI: ALFA + " ÖRNEKKÖY ŞUBESİ"}])
    [document] = compute_documents(job)
    record_values(job, document, template.id, voted_values(job, template, document))
    [item] = plan_export(job, {template.id: template})
    assert item.name == "4567 - " + ALFA + " ÖRNEKKÖY ŞUBESİ"
    assert item.checks == []  # the old name, the tax number: not on this document
    template.set_strip_suffixes(YENI, True)
    [item] = plan_export(job, {template.id: template})
    assert item.name == "4567 - ALFAKENT ÖRNEK GIDA TEKSTİL SANAYİ VE TİCARET"
    assert item.values[YENI] == ALFA + " ÖRNEKKÖY ŞUBESİ"  # the index keeps the whole name
