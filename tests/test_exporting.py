import shutil
import threading
import time

import openpyxl
import pikepdf
import pytest
from conftest import GRAFT_EXPECTED, needs_tesseract
from fakes import add_text, make_pdf, qr_page, text_page

from evrakci.pipeline.exporting import ExportError, export_job, may_delete_after_export
from evrakci.pipeline.ocr.engine import EngineUnavailable, Word
from evrakci.pipeline.ocr.textlayer import TextLayerResult
from evrakci.pipeline.readers import Places
from evrakci.pipeline.store import JobStore
from evrakci.pipeline.templates.model import Anchor, Section, Template


class Ok:
    def available(self):
        return None


class Missing:
    def available(self):
        return "Tesseract programı bulunamadı"


def _job(tmp_path):
    pdf = make_pdf(tmp_path / "in.pdf", [text_page("A"), qr_page(), text_page("B")])
    store = JobStore(tmp_path / "jobs")
    job = store.create_job("İş", [pdf])
    return store, job


@pytest.fixture
def in_turn(monkeypatch):
    """One document at a time, for fakes that answer by the order of the calls."""
    from evrakci.pipeline import exporting

    monkeypatch.setattr(exporting, "default_workers", lambda: 1)


def test_export_writes_documents_and_index_with_progress(tmp_path):
    store, job = _job(tmp_path)
    seen = []
    result = export_job(job, store.batch_files(job), {}, tmp_path / "out", with_layer=False,
                        progress=lambda stage, done, total: seen.append((stage, done, total)))
    assert [p.name for p in result.paths] == ["belge_001.pdf", "belge_002.pdf"]
    assert (tmp_path / "out" / "index.xlsx").is_file()
    assert ("write", 2, 2) in seen


def test_layer_results_are_recorded_and_failures_name_what_was_done(tmp_path, in_turn):
    store, job = _job(tmp_path)
    calls = []

    def flaky(src, dst, tessdata=None, **kwargs):
        calls.append(dst.name)
        if len(calls) == 2:
            raise EngineUnavailable("disk dolu")
        shutil.copy(src, dst)
        return TextLayerResult(dst, False, "PDF/A doğrulanamadı")

    with pytest.raises(ExportError) as error:
        export_job(job, store.batch_files(job), {}, tmp_path / "out", engine=Ok(),
                   add_layer=flaky, tessdata=None)
    assert "belge_002.pdf: disk dolu" in str(error.value) and "belge_001.pdf" in str(error.value)
    # the files and index.xlsx are on disk: the job records that, with the sheet's time
    from datetime import datetime

    from evrakci.pipeline.index import format_time

    assert job.last_export is not None and job.last_export.documents == 2
    from evrakci.pipeline.job import job_state

    assert job.last_export.state == job_state(job)  # Q-27: what the printed subtitle compares
    summary = openpyxl.load_workbook(tmp_path / "out" / "index.xlsx")["Özet"]
    cells = {row[0].value: row[1].value for row in summary.iter_rows()}
    assert cells["Dışa aktarma zamanı"] == format_time(
        datetime.fromisoformat(job.last_export.at))


def _many(tmp_path, monkeypatch, documents=6):
    """A job of one-page documents, exported with four pages at once."""
    from evrakci.pipeline import exporting

    monkeypatch.setattr(exporting, "default_workers", lambda: 4)
    pages = [page for n in range(documents) for page in (text_page(str(n)), qr_page())][:-1]
    store = JobStore(tmp_path / "jobs")
    return store, store.create_job("İş", [make_pdf(tmp_path / "in.pdf", pages)])


def test_documents_get_their_layer_side_by_side_in_their_own_order(tmp_path, monkeypatch):
    store, job = _many(tmp_path, monkeypatch)
    together = threading.Barrier(4, timeout=10)
    seen = []

    def layer(src, dst, tessdata=None, **kwargs):
        number = int(src.stem[-3:])
        if number <= 4:
            together.wait()  # only passes when four documents are worked on at once
        shutil.copy(src, dst)
        return TextLayerResult(dst, False, f"not {number}")

    result = export_job(job, store.batch_files(job), {}, tmp_path / "out", engine=Ok(),
                        add_layer=layer,
                        progress=lambda stage, done, total: seen.append((stage, done)))
    assert [i.pdfa_note for i in result.items] == [f"not {n}" for n in range(1, 7)]
    assert [done for stage, done in seen if stage == "layer"] == list(range(7))
    assert not list((tmp_path / "out").glob("**/*.gecici"))


def test_a_failed_document_leaves_the_later_ones_as_written(tmp_path, monkeypatch):
    store, job = _many(tmp_path, monkeypatch)
    later = threading.Event()

    def layer(src, dst, tessdata=None, **kwargs):
        number = int(src.stem[-3:])
        if number == 2:
            later.wait(10)  # the third is finished before the second fails
            raise EngineUnavailable("disk dolu")
        dst.write_bytes(b"katman")
        if number == 3:
            later.set()
        return TextLayerResult(dst, True)

    with pytest.raises(ExportError) as error:
        export_job(job, store.batch_files(job), {}, tmp_path / "out", engine=Ok(),
                   add_layer=layer)
    assert "belge_002.pdf: disk dolu" in str(error.value)
    assert "metin katmanı eklenenler: belge_001.pdf." in str(error.value)
    written = {p.name: p.read_bytes() for p in (tmp_path / "out").iterdir()}
    assert written["belge_001.pdf"] == b"katman" and written["belge_003.pdf"][:4] == b"%PDF"
    assert not [name for name in written if name.endswith(".gecici")]


def test_a_stopped_export_begins_no_document_that_waits_for_a_place(tmp_path, monkeypatch):
    store, job = _many(tmp_path, monkeypatch)
    from evrakci.pipeline import exporting

    monkeypatch.setattr(exporting, "Places", lambda count: Places(1))
    begun = []

    def layer(src, dst, tessdata=None, **kwargs):
        begun.append(src.name)
        time.sleep(0.2)
        shutil.copy(src, dst)
        return TextLayerResult(dst, True)

    def stop(stage, done, total):
        if stage == "layer" and done == 1:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        export_job(job, store.batch_files(job), {}, tmp_path / "out", engine=Ok(),
                   add_layer=layer, progress=stop)
    assert len(begun) <= 2
    assert not list((tmp_path / "out").glob("**/*.gecici"))


def test_missing_engine_stops_before_anything_is_written(tmp_path):
    store, job = _job(tmp_path)
    with pytest.raises(EngineUnavailable):
        export_job(job, store.batch_files(job), {}, tmp_path / "out", engine=Missing())
    assert not (tmp_path / "out").exists()


def test_folder_with_an_earlier_export_is_refused(tmp_path):
    store, job = _job(tmp_path)
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "eski.pdf").write_bytes(b"x")
    with pytest.raises(ExportError, match="aynı adlı dosya var: eski.pdf"):
        export_job(job, store.batch_files(job), {}, tmp_path / "out", with_layer=False)


def test_pdfa_failure_is_a_note_not_a_check(tmp_path):
    store, job = _job(tmp_path)

    def not_pdfa(src, dst, tessdata=None, **kwargs):
        shutil.copy(src, dst)
        return TextLayerResult(dst, False, "PDF/A doğrulanamadı")

    result = export_job(job, store.batch_files(job), {}, tmp_path / "out", engine=Ok(),
                        add_layer=not_pdfa)
    assert result.items
    for item in result.items:
        assert item.pdfa is False and item.pdfa_note == "PDF/A doğrulanamadı"
        assert not any("PDF/A" in c for c in item.checks)
    assert result.needing_check == 0
    assert may_delete_after_export(result)
    sheet = openpyxl.load_workbook(tmp_path / "out" / "index.xlsx")["Belgeler"]
    assert [row[5].value for row in sheet.iter_rows(min_row=2)] == ["hayır", "hayır"]
    assert [row[6].value for row in sheet.iter_rows(min_row=2)] == ["hayır", "hayır"]


def test_one_time_goes_to_the_sheet_and_the_job(tmp_path):
    from datetime import datetime

    store, job = _job(tmp_path)
    result = export_job(job, store.batch_files(job), {}, tmp_path / "out", with_layer=False)
    assert job.last_export is not None
    assert job.last_export.documents == len(result.items)
    assert job.last_export.needing_check == result.needing_check
    assert job.last_export.folder == str(tmp_path / "out")
    moment = datetime.fromisoformat(job.last_export.at)
    book = openpyxl.load_workbook(tmp_path / "out" / "index.xlsx")
    summary = {r[0].value: r[1].value for r in book["Özet"].iter_rows()}
    assert summary["Dışa aktarma zamanı"] == moment.strftime("%d.%m.%Y %H:%M")
    assert summary["İş adı"] == "İş"
    assert summary["Belge sayısı"] == str(len(result.items))


def test_check_sheet_rows_equal_needing_check_with_a_pdfa_failure(tmp_path):
    store, job = _job(tmp_path)

    def not_pdfa(src, dst, tessdata=None, **kwargs):
        shutil.copy(src, dst)
        return TextLayerResult(dst, False, "PDF/A doğrulanamadı")

    result = export_job(job, store.batch_files(job), {}, tmp_path / "out", engine=Ok(),
                        add_layer=not_pdfa)
    sheet = openpyxl.load_workbook(tmp_path / "out" / "index.xlsx")["Kontrol gerekenler"]
    rows = [[c.value for c in row] for row in sheet.iter_rows(min_row=2)]
    assert result.needing_check == 0
    assert rows == [["Kontrol gerektiren belge yok.", None, None, None]]


def _named_job(tmp_path):
    """Three documents with a template: two share a long name, one has a forbidden character."""
    from evrakci.pipeline.cuts import compute_documents, record_values
    from evrakci.pipeline.templates.model import Template
    from evrakci.pipeline.templates.values import VariableValue

    pdf = make_pdf(tmp_path / "in.pdf", [text_page("A"), qr_page(), text_page("B"), qr_page(),
                                         text_page("C")])
    store = JobStore(tmp_path / "jobs")
    job = store.create_job("İş", [pdf])
    template = Template(id="t1", name="Deneme")
    no = template.add_variable("Kayıt No")
    name = template.add_variable("Ünvan")
    template.set_pattern("{Kayıt No}_{Ünvan}")
    job.apply_template(job.ordered_page_ids(), "t1")
    texts = ["Ü" * 60, "Ü" * 60, "A/B"]
    for document, text in zip(compute_documents(job), texts, strict=True):
        record_values(job, document, "t1", {no.key: VariableValue("1", 0.9, 0, False),
                                            name.key: VariableValue(text, 0.9, 0, False)})
    return store, job, {"t1": template}


def test_plan_names_equals_the_names_export_job_writes(tmp_path):
    from evrakci.pipeline.exporting import plan_names

    store, job, templates = _named_job(tmp_path)
    from evrakci.pipeline import naming

    # a long folder path that still leaves 40 units for a name (the temp folder itself is
    # much deeper on Windows): the names are cut, then clash
    room = naming.PATH_LIMIT - len(str(tmp_path.resolve())) - len(naming._LONGEST_SUFFIX) - 2
    out = tmp_path / ("d" * (room - 40))
    planned = plan_names(job, templates, out)
    result = export_job(job, store.batch_files(job), templates, out, with_layer=False)
    assert [f"{i.name}.pdf" for i in planned] == [p.name for p in result.paths]
    assert [i.name_note for i in planned] == [i.name_note for i in result.items]
    assert planned[0].name_note == "Dosya adı kısaltıldı (klasör yolu uzun)"
    assert planned[1].name_note.startswith("Ad çakışması")
    assert len({p.name for p in result.paths}) == 3


# -- "Hassas alan": sensitive areas kept out of the text layer ---------------------------------

class LabelPages(Ok):
    """Page words per call, in order: the label on some pages, nothing on others."""

    def __init__(self, *pages):
        self.pages = list(pages)

    def read_page(self, image):
        found = self.pages.pop(0)
        if isinstance(found, Exception):
            raise found
        return [Word("Gizli", (300, 400, 420, 440), 0.9)] if found else []


def sensitive_template():
    t = Template(id="t1", name="Hassas")
    t.add_variable("Kod")
    t.add_section("Kod", Section(1, (0.0, 0.0, 210.0, 297.0), sensitive=True,
                                 anchor=Anchor(["Gizli"], None, (1.0, -1.0, 80.0, 6.0))))
    return t


def _sensitive_job(tmp_path):
    store, job = _job(tmp_path)
    job.apply_template(job.ordered_page_ids(), "t1")
    return store, job


def _recording(seen, withheld=()):
    def layer(src, dst, tessdata=None, **kwargs):
        seen.append(kwargs.get("blank"))
        shutil.copy(src, dst)
        return TextLayerResult(dst, True, None, withheld)
    return layer


def test_sensitive_area_goes_to_the_layer_and_a_missing_label_is_a_check(tmp_path, in_turn):
    store, job = _sensitive_job(tmp_path)
    seen = []
    result = export_job(job, store.batch_files(job), {"t1": sensitive_template()},
                        tmp_path / "out", engine=LabelPages(True, False),
                        add_layer=_recording(seen))
    first, second = seen
    assert list(first) == [0] and len(first[0]) == 1
    x0, y0, x1, y1 = first[0][0]
    assert x0 <= 420 < x1 and y0 < 400 < y1  # the value region right of the label, padded
    assert second == {0: None}
    assert "Hassas alan bulunamadı: sayfa 1" not in result.items[0].checks
    assert "Hassas alan bulunamadı: sayfa 1" in result.items[1].checks
    assert not may_delete_after_export(result)
    sheet = openpyxl.load_workbook(tmp_path / "out" / "index.xlsx")["Belgeler"]
    assert "Hassas alan bulunamadı: sayfa 1" in " ".join(
        str(cell.value) for row in sheet.iter_rows(min_row=3) for cell in row)


def test_a_failed_look_for_the_label_withholds_the_page(tmp_path, in_turn):
    store, job = _sensitive_job(tmp_path)
    seen = []
    result = export_job(job, store.batch_files(job), {"t1": sensitive_template()},
                        tmp_path / "out", engine=LabelPages(EngineUnavailable("x"), True),
                        add_layer=_recording(seen))
    assert seen[0] == {0: None} and "Hassas alan bulunamadı: sayfa 1" in result.items[0].checks


def test_withheld_pages_are_listed_as_checks(tmp_path):
    store, job = _sensitive_job(tmp_path)
    result = export_job(job, store.batch_files(job), {"t1": sensitive_template()},
                        tmp_path / "out", engine=LabelPages(True, True),
                        add_layer=_recording([], withheld=(0,)))
    assert all("metin katmanı eklenmedi: sayfa 1" in item.checks for item in result.items)


def test_no_sensitive_section_passes_no_blank(tmp_path):
    store, job = _sensitive_job(tmp_path)
    t = Template(id="t1", name="Düz")
    t.add_variable("Kod")
    seen = []
    export_job(job, store.batch_files(job), {"t1": t}, tmp_path / "out", engine=Ok(),
               add_layer=_recording(seen))
    assert seen == [None, None]


@needs_tesseract
@pytest.mark.parametrize("tag", [300, 96])  # 96: a wrong tag, the page claims 656 x 928 mm
def test_export_keeps_a_sensitive_value_out_of_the_searchable_text(tmp_path, tag):
    from fakes import a4_300, page_text

    from evrakci.pipeline.ocr.tesseract import default_engine

    page = a4_300([("Örnek Kayıt Şişli 2026", (20, 30)), ("Parola: Kasımpatı 98765", (20, 60)),
                   ("Defter Merkez 4321", (20, 90))])
    pdf = make_pdf(tmp_path / "in.pdf", [page], dpi=tag)
    store = JobStore(tmp_path / "jobs")
    job = store.create_job("İş", [pdf])
    job.apply_template(job.ordered_page_ids(), "t1")
    t = Template(id="t1", name="Hassas")
    t.add_variable("Kod")
    t.add_section("Kod", Section(1, (0.0, 0.0, 210.0, 297.0), sensitive=True,
                                 anchor=Anchor(["Parola"], None, (1.0, -1.0, 120.0, 8.0))))
    result = export_job(job, store.batch_files(job), {"t1": t}, tmp_path / "out",
                        engine=default_engine())
    text = page_text(result.paths[0], 0)
    assert "98765" not in text and "Kasımpatı" not in text
    _public_text_kept_or_page_withheld(result, text)


# -- fix round 1: real extraction, no fakes ------------------------------------------------------

def _public_text_kept_or_page_withheld(result, text, public=("4321", "2026")):
    """With the graft (Tesseract 5+) the public words stay and no check is raised. On
    Tesseract 4 the page is withheld whole: no text layer, and the export says so."""
    if GRAFT_EXPECTED:
        assert all(word in text for word in public)
        assert not any("Hassas" in c or "metin katmanı" in c for c in result.items[0].checks)
    else:
        assert text.strip() == ""
        assert "metin katmanı eklenmedi: sayfa 1" in result.items[0].checks


PUBLIC_LINES = [("Örnek Kayıt Şişli 2026", (20, 30)), ("Defter Merkez 4321", (20, 250))]


def _sensitive(template_id="t1", range_mm=(1.0, -1.0, 120.0, 8.0)):
    t = Template(id=template_id, name="Hassas")
    t.add_variable("Kod")
    t.add_section("Kod", Section(1, (0.0, 0.0, 210.0, 297.0), sensitive=True,
                                 anchor=Anchor(["Parola"], None, range_mm)))
    return t


def _scan_job(tmp_path, pages, hidden=None):
    from fakes import a4_300

    pdf = make_pdf(tmp_path / "in.pdf", [a4_300(PUBLIC_LINES + lines) for lines in pages],
                   dpi=300)
    if hidden:  # a scanner's own invisible text layer holding the secret
        add_text(pdf, hidden, 72, 600, invisible=True)
    store = JobStore(tmp_path / "jobs")
    return store, store.create_job("İş", [pdf])


def _texts(result):
    from fakes import page_text

    with pikepdf.open(result.paths[0]) as pdf:
        count = len(pdf.pages)
    return [page_text(result.paths[0], index) for index in range(count)]


def _engine():
    from evrakci.pipeline.ocr.tesseract import default_engine

    return default_engine()


@needs_tesseract
@pytest.mark.parametrize("first", ["t0", None])
def test_mixed_templates_withhold_a_later_page_with_a_sensitive_section(tmp_path, first):
    secret = [("Parola: Kasımpatı 98765", (20, 60))]
    store, job = _scan_job(tmp_path, [secret, secret])
    page_ids = job.ordered_page_ids()
    if first:
        job.apply_template(page_ids[:1], first)
    job.apply_template(page_ids[1:], "t1")
    plain = Template(id="t0", name="Düz")
    plain.add_variable("Kod")
    result = export_job(job, store.batch_files(job), {"t0": plain, "t1": _sensitive()},
                        tmp_path / "out", engine=_engine())
    assert len(result.paths) == 1
    first_text, second_text = _texts(result)
    assert "98765" in first_text  # page 1 has no sensitive section
    assert "98765" not in second_text and "4321" not in second_text  # withheld whole
    assert "Hassas alan bulunamadı: sayfa 2" in result.items[0].checks


@needs_tesseract
@pytest.mark.parametrize("with_layer", [True, False])
def test_a_scanners_hidden_text_never_survives_on_a_sensitive_page(tmp_path, with_layer):
    store, job = _scan_job(tmp_path, [[("Parola: Kasımpatı 98765", (20, 60))]],
                           hidden="ZEMHERI 55555")
    job.apply_template(job.ordered_page_ids(), "t1")
    result = export_job(job, store.batch_files(job), {"t1": _sensitive()}, tmp_path / "out",
                        with_layer=with_layer, engine=_engine() if with_layer else None)
    (text,) = _texts(result)
    assert "55555" not in text and "ZEMHERI" not in text and "98765" not in text
    if with_layer:
        _public_text_kept_or_page_withheld(result, text)


@needs_tesseract
def test_born_digital_text_in_a_sensitive_area_is_removed(tmp_path):
    store, job = _scan_job(tmp_path, [[("Parola:", (20, 60))]])
    add_text(store.batch_files(job)[job.batches[0].id], "ZEMHERI 55555", 283,
             842 - 64 / 25.4 * 72, invisible=False)
    job.apply_template(job.ordered_page_ids(), "t1")
    result = export_job(job, store.batch_files(job), {"t1": _sensitive()}, tmp_path / "out",
                        engine=_engine())
    (text,) = _texts(result)
    assert "55555" not in text and "ZEMHERI" not in text
    if GRAFT_EXPECTED:
        assert "4321" in text
    else:
        assert text.strip() == ""
        assert "metin katmanı eklenmedi: sayfa 1" in result.items[0].checks


@needs_tesseract
def test_a_value_past_the_gap_but_inside_the_range_is_blanked(tmp_path):
    store, job = _scan_job(tmp_path, [[("Parola: Kasımpatı", (20, 60)), ("98765", (130, 60))]])
    job.apply_template(job.ordered_page_ids(), "t1")
    result = export_job(job, store.batch_files(job), {"t1": _sensitive()}, tmp_path / "out",
                        engine=_engine())
    (text,) = _texts(result)
    assert "98765" not in text and "Kasımpatı" not in text
    _public_text_kept_or_page_withheld(result, text)


@needs_tesseract
def test_every_place_a_repeated_label_is_found_is_blanked(tmp_path):
    store, job = _scan_job(tmp_path, [[("Parola: 11111", (20, 60)),
                                       ("Parola: 98765", (20, 150))]])
    job.apply_template(job.ordered_page_ids(), "t1")
    result = export_job(job, store.batch_files(job), {"t1": _sensitive()}, tmp_path / "out",
                        engine=_engine())
    (text,) = _texts(result)
    assert "11111" not in text and "98765" not in text
    _public_text_kept_or_page_withheld(result, text)


# -- fix round 2: the write stage never leaves a sensitive page's own text behind -------------


class Stop(Exception):
    """Like the window's Cancelled: raised by progress when Durdur is pressed."""


def _two_hidden_documents(tmp_path, two_batches=False):
    """Two documents on a sensitive template, every page carrying hidden 'ZEMHERI 55555'."""
    from fakes import a4_300

    page = a4_300(PUBLIC_LINES)
    if two_batches:
        pdfs = [make_pdf(tmp_path / "in1.pdf", [page, qr_page()], dpi=300),
                make_pdf(tmp_path / "in2.pdf", [page], dpi=300)]
    else:
        pdfs = [make_pdf(tmp_path / "in.pdf", [page, qr_page(), page], dpi=300)]
    for pdf in pdfs:
        with pikepdf.open(pdf) as opened:
            count = len(opened.pages)
        for index in range(count):
            add_text(pdf, "ZEMHERI 55555", 72, 600, invisible=True, page=index)
    store = JobStore(tmp_path / "jobs")
    job = store.create_job("İş", pdfs)
    job.apply_template(job.ordered_page_ids(), "t1")
    return store, job


def _pdfs_with_secret(folder):
    from fakes import page_text

    found = []
    for path in sorted(folder.glob("**/*.pdf")):
        with pikepdf.open(path) as pdf:
            count = len(pdf.pages)
        if any("ZEMHERI" in page_text(path, index) for index in range(count)):
            found.append(path.name)
    return found


@pytest.mark.parametrize("stop", [Stop, KeyboardInterrupt])
def test_stop_during_the_write_stage_leaves_no_secret_on_disk(tmp_path, stop):
    store, job = _two_hidden_documents(tmp_path)

    def progress(stage, done, total):
        if stage == "write" and done == 1:
            raise stop()

    with pytest.raises(stop):
        export_job(job, store.batch_files(job), {"t1": _sensitive()}, tmp_path / "out",
                   with_layer=False, progress=progress)
    out = tmp_path / "out"
    assert list(out.glob("**/*.pdf"))  # the first file was written, and cleared
    assert _pdfs_with_secret(out) == []


def test_an_interruption_before_a_file_is_cleared_deletes_it(tmp_path, monkeypatch):
    from evrakci.pipeline import exporting

    store, job = _two_hidden_documents(tmp_path)
    real = exporting.strip_text
    calls = []

    def interrupted(path, pages):
        calls.append(path)
        if len(calls) == 2:
            raise KeyboardInterrupt
        real(path, pages)

    monkeypatch.setattr(exporting, "strip_text", interrupted)
    with pytest.raises(KeyboardInterrupt):
        export_job(job, store.batch_files(job), {"t1": _sensitive()}, tmp_path / "out",
                   with_layer=False)
    out = tmp_path / "out"
    assert [p.name for p in out.glob("**/*.pdf")] == [calls[0].name]  # second one deleted
    assert _pdfs_with_secret(out) == []


def test_an_error_on_the_second_file_leaves_the_first_clean(tmp_path):
    store, job = _two_hidden_documents(tmp_path, two_batches=True)
    files = store.batch_files(job)
    second = files[job.batches[1].id]
    second.write_bytes(second.read_bytes()[:300])  # unreadable
    with pytest.raises(ExportError):
        export_job(job, files, {"t1": _sensitive()}, tmp_path / "out", with_layer=False)
    out = tmp_path / "out"
    assert len(list(out.glob("**/*.pdf"))) == 1
    assert _pdfs_with_secret(out) == []


def test_a_failed_clear_deletes_that_file_with_a_turkish_message(tmp_path, monkeypatch):
    from evrakci.pipeline import exporting

    store, job = _two_hidden_documents(tmp_path)

    def broken(path, pages):
        raise EngineUnavailable("bozuk")

    monkeypatch.setattr(exporting, "strip_text", broken)
    with pytest.raises(ExportError, match="hassas alan metinden çıkarılamadı; dosya silindi"):
        export_job(job, store.batch_files(job), {"t1": _sensitive()}, tmp_path / "out",
                   with_layer=False)
    assert list((tmp_path / "out").glob("**/*.pdf")) == []


# -- fix round 3: the backstop only ever deletes a file this run created ------------------------


def _unlinks(monkeypatch):
    import pathlib

    seen = []
    real = pathlib.Path.unlink

    def recording(self, *args, **kwargs):
        seen.append(self)
        return real(self, *args, **kwargs)

    monkeypatch.setattr(pathlib.Path, "unlink", recording)
    return seen


def test_an_earlier_upper_case_pdf_survives_a_refused_export(tmp_path, monkeypatch):
    store, job = _two_hidden_documents(tmp_path)
    out = tmp_path / "out" / "Kontrol gerekenler"
    out.mkdir(parents=True)
    earlier = out / "belge_001.PDF"
    earlier.write_bytes(b"onceki")
    seen = _unlinks(monkeypatch)
    with pytest.raises(ExportError, match="belge_001.PDF"):
        export_job(job, store.batch_files(job), {"t1": _sensitive()}, tmp_path / "out",
                   with_layer=False)
    assert earlier.read_bytes() == b"onceki"
    # On FAT, exFAT or APFS "belge_001.pdf" is that same file: it must not even be tried.
    assert not [p for p in seen if p.name.casefold() == "belge_001.pdf"]


def test_a_file_another_program_made_meanwhile_is_never_deleted(tmp_path, monkeypatch):
    store, job = _two_hidden_documents(tmp_path)
    out = tmp_path / "out"
    theirs = []

    def progress(stage, done, total):
        if stage == "write" and done == 1:  # another program takes the next name
            (first,) = out.glob("**/belge_001.pdf")
            theirs.append(first.with_name("belge_002.pdf"))
            with pikepdf.new() as other:
                other.add_blank_page()
                other.save(theirs[0])
            theirs.append(theirs[0].read_bytes())

    seen = _unlinks(monkeypatch)
    with pytest.raises(ExportError):
        export_job(job, store.batch_files(job), {"t1": _sensitive()}, out,
                   with_layer=False, progress=progress)
    assert theirs[0].read_bytes() == theirs[1] and theirs[0] not in seen
    assert _pdfs_with_secret(out) == []
