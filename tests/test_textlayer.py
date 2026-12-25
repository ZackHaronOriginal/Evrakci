import os

import ocrmypdf
import pikepdf
import pytest
from conftest import GRAFT_EXPECTED, needs_tesseract
from fakes import a4_with, add_text, make_pdf, page_text, render_line, text_page

from evrakci.pipeline.ocr.engine import EngineUnavailable
from evrakci.pipeline.ocr.textlayer import add_text_layer


def scan(folder):
    folder.mkdir(parents=True, exist_ok=True)
    line = a4_with(render_line("Örnek Kayıt Şişli 2026", 30), (20, 30))
    return make_pdf(folder / "giriş.pdf", [line, text_page()])


@needs_tesseract
def test_pdfa_with_turkish_text(tmp_path):
    folder = tmp_path / "Şükrü"
    out = folder / "çıktı.pdf"
    result = add_text_layer(scan(folder), out)
    assert result.pdfa and result.note is None and result.path == out
    with pikepdf.open(out) as pdf:
        assert pdf.open_metadata().pdfa_status == "2B"
    assert "Örnek Kayıt Şişli 2026" in page_text(out, 0)


@needs_tesseract
def test_falls_back_to_plain_pdf(tmp_path, monkeypatch):
    real = ocrmypdf.ocr
    calls = []

    def flaky(*args, **kwargs):
        calls.append(kwargs["output_type"])
        if kwargs["output_type"].startswith("pdfa"):
            return ocrmypdf.ExitCode.pdfa_conversion_failed
        return real(*args, **kwargs)

    monkeypatch.setattr(ocrmypdf, "ocr", flaky)
    out = tmp_path / "o.pdf"
    result = add_text_layer(scan(tmp_path), out)
    assert calls == ["pdfa-2", "pdf"]
    assert not result.pdfa and "PDF/A" in result.note and out.is_file()
    assert "Örnek" in page_text(out, 0)


@needs_tesseract
def test_page_with_existing_text_kept(tmp_path):
    src = scan(tmp_path)
    with pikepdf.open(src, allow_overwriting_input=True) as pdf:
        page = pikepdf.Page(pdf.pages[1])
        font = pdf.make_indirect(
            pikepdf.Dictionary(
                Type=pikepdf.Name.Font, Subtype=pikepdf.Name.Type1, BaseFont=pikepdf.Name.Helvetica
            )
        )
        name = page.add_resource(font, pikepdf.Name.Font, prefix="F")
        text = f"BT {name} 12 Tf 50 50 Td (Dijital metin) Tj ET".encode()
        page.contents_add(pdf.make_stream(text))
        pdf.save(src)
    out = tmp_path / "o.pdf"
    result = add_text_layer(src, out)
    assert out.is_file() and result.path == out
    assert "Dijital metin" in page_text(out, 1)


@needs_tesseract
def test_real_pdfa_failure_falls_back(tmp_path):
    src = scan(tmp_path)
    with pikepdf.open(src, allow_overwriting_input=True) as pdf:  # text with a missing font
        pikepdf.Page(pdf.pages[1]).contents_add(pdf.make_stream(b"BT /Yok 12 Tf (x) Tj ET"))
        pdf.save(src)
    result = add_text_layer(src, tmp_path / "o.pdf")
    assert not result.pdfa and result.note.startswith("PDF/A doğrulanamadı; normal PDF yazıldı")
    assert "Örnek" in page_text(tmp_path / "o.pdf", 0)


@needs_tesseract
def test_encrypted_input(tmp_path):
    src = scan(tmp_path)
    locked = tmp_path / "kilitli.pdf"
    with pikepdf.open(src) as pdf:
        pdf.save(locked, encryption=pikepdf.Encryption(user="x", owner="y"))
    with pytest.raises(EngineUnavailable, match="şifreli"):
        add_text_layer(locked, tmp_path / "o.pdf")


@needs_tesseract
def test_plain_pdf_option(tmp_path):
    out = tmp_path / "o.pdf"
    result = add_text_layer(scan(tmp_path), out, pdfa=False)
    assert not result.pdfa and result.note is None
    with pikepdf.open(out) as pdf:
        assert pdf.open_metadata().pdfa_status == ""
    assert "Örnek" in page_text(out, 0)


@needs_tesseract
def test_broken_input_turkish_message(tmp_path):
    bad = tmp_path / "bozuk.pdf"
    bad.write_bytes(scan(tmp_path).read_bytes()[:400])
    with pytest.raises(EngineUnavailable) as caught:
        add_text_layer(bad, tmp_path / "o.pdf")
    assert "PDF okunamadı veya bozuk: bozuk.pdf" in str(caught.value)
    assert "()" not in str(caught.value)


def test_ocrmypdf_logging_quiet():
    import logging

    import evrakci.pipeline.ocr.textlayer  # noqa: F401

    assert logging.getLogger("ocrmypdf").getEffectiveLevel() >= logging.ERROR


@needs_tesseract
def test_fresh_data_folder_end_to_end(tmp_path):
    import shutil

    from evrakci.pipeline.ocr.tesseract import TessData, system_tessdata

    folder = tmp_path / "Şükrü" / "veri"
    folder.mkdir(parents=True)
    shutil.copy(system_tessdata() / "tur.traineddata", folder)
    out = tmp_path / "o.pdf"
    result = add_text_layer(scan(tmp_path), out, tessdata=TessData("tur", folder))
    assert result.pdfa and "Örnek" in page_text(out, 0)


@needs_tesseract
def test_no_page_picture_stays_in_the_temp_folder(tmp_path, monkeypatch):
    import tempfile

    temp = tmp_path / "gecici"
    temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    for name in ("TEMP", "TMP", "TMPDIR"):
        monkeypatch.setenv(name, str(temp))
    add_text_layer(scan(tmp_path), tmp_path / "o.pdf")
    assert not list(temp.rglob("*"))


@needs_tesseract
@pytest.mark.skipif(os.name != "nt", reason="Windows' short names and code pages")
def test_reads_for_a_windows_user_with_turkish_letters_in_the_name(tmp_path, monkeypatch):
    import shutil

    from evrakci.pipeline.ocr.tesseract import TessData, TesseractEngine, system_tessdata

    monkeypatch.delenv("EVRAKCI_ASCII_KOK", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Şükrü" / "Local"))
    (tmp_path / "pd").mkdir()
    monkeypatch.setenv("ProgramData", str(tmp_path / "pd"))
    folder = tmp_path / "Şükrü" / "Programs" / "tessdata"
    shutil.copytree(system_tessdata(), folder)
    engine = TesseractEngine("tur", folder)
    assert "Örnek" in engine.read_region(render_line("Örnek Kayıt", 30)).text
    out = tmp_path / "o.pdf"
    add_text_layer(scan(tmp_path), out, tessdata=TessData("tur", folder))
    assert "Örnek" in page_text(out, 0)


def test_prefix_restored(monkeypatch, tmp_path):
    import os

    from evrakci.pipeline.ocr.textlayer import _ENVIRONMENT

    monkeypatch.delenv("TESSDATA_PREFIX", raising=False)
    with _ENVIRONMENT.use(tmp_path):
        with _ENVIRONMENT.use(tmp_path):  # a second document at the same time
            pass
        assert os.environ["TESSDATA_PREFIX"] == str(tmp_path)
    assert "TESSDATA_PREFIX" not in os.environ


def test_other_language_data_waits_for_the_running_call(monkeypatch, tmp_path):
    import os
    import threading

    from evrakci.pipeline.ocr.textlayer import _ENVIRONMENT

    monkeypatch.delenv("TESSDATA_PREFIX", raising=False)
    seen = []

    def other():
        with _ENVIRONMENT.use(tmp_path / "b"):
            seen.append(os.environ["TESSDATA_PREFIX"])

    thread = threading.Thread(target=other)
    with _ENVIRONMENT.use(tmp_path / "a"):
        thread.start()
        thread.join(0.2)
        assert thread.is_alive() and not seen
        assert os.environ["TESSDATA_PREFIX"] == str(tmp_path / "a")
    thread.join(5)
    assert seen == [str(tmp_path / "b")] and "TESSDATA_PREFIX" not in os.environ


def test_page_pictures_are_kept_unpacked_with_the_same_pixels(tmp_path):
    """OCRmyPDF's own names are replaced: a new version that renames them must be noticed."""
    import inspect

    from ocrmypdf import _pipeline
    from ocrmypdf._pipelines import ocr as pipeline
    from ocrmypdf.builtin_plugins import pypdfium as rasterizer
    from PIL import Image

    from evrakci.pipeline.ocr import layer_plugin

    assert rasterizer._pdfium_lock is layer_plugin.PDFIUM_LOCK
    source = inspect.getsource(rasterizer.rasterize_pdf_page)
    assert "_save_image(" in source and "_pdfium_lock" in source
    source = inspect.getsource(pipeline)
    assert " postprocess(" in source and " report_output_pdf(" in source
    source = inspect.getsource(_pipeline.finish_output_pdf)
    for name in ("try_speculative_pdfa", "_final_speculative_pdfa_passes"):
        assert f"{name}(" in source and hasattr(getattr(_pipeline, name), "__wrapped__")
    for mode in ("L", "RGB", "1", "P"):
        image = Image.effect_noise((300, 200), 60).convert(mode)
        image.info["dpi"] = (300.0, 300.0)
        picture = tmp_path / f"{mode}.png"  # Windows does not write over an open TIFF
        rasterizer._save_image(image, picture, "PNG")
        with Image.open(picture) as saved:
            assert saved.mode == mode and saved.tobytes() == image.tobytes()
            assert round(saved.info["dpi"][0]) == 300


def test_a_warning_elsewhere_does_not_cost_a_file_its_pdfa(monkeypatch):
    from ocrmypdf.exceptions import PdfaConversionFailedError

    from evrakci.pipeline.ocr.layer_plugin import _twice

    answers = iter([PdfaConversionFailedError("a warning"), True])

    def check():
        answer = next(answers)
        if answer is True:
            return answer
        raise answer

    assert _twice(check)() is True
    answers = iter([PdfaConversionFailedError("a"), PdfaConversionFailedError("b")])
    with pytest.raises(PdfaConversionFailedError, match="b"):
        _twice(check)()


@needs_tesseract
@pytest.mark.parametrize("answer", ["page", None])
def test_the_loaded_tesseract_reads_the_page_or_leaves_it_to_a_new_one(
        tmp_path, monkeypatch, answer):
    from evrakci.pipeline.ocr import layer_plugin

    page = (b"  <div class='ocr_page' id='page_1' title='bbox 0 0 2480 3508; ppageno 0'>\n"
            b"   <div class='ocr_carea' id='b' title='bbox 100 100 900 160'>\n"
            b"    <p class='ocr_par' id='p' lang='tur' title='bbox 100 100 900 160'>\n"
            b"     <span class='ocr_line' id='l' title='bbox 100 100 900 160; baseline 0 0; "
            b"x_size 60'><span class='ocrx_word' id='w' title='bbox 100 100 900 160; "
            b"x_wconf 90'>Yuklenen</span></span>\n    </p>\n   </div>\n  </div>\n"
) if answer else None
    asked = []

    def read(command, image, psm, timeout, options, form, dpi):
        asked.append((command[1], image.mode, psm, form, dpi))
        return page

    monkeypatch.setattr(layer_plugin, "reader_beside", lambda program: program)
    monkeypatch.setattr(layer_plugin._LOADED, "read", read)
    out = tmp_path / "o.pdf"
    result = add_text_layer(scan(tmp_path), out)
    assert result.pdfa and asked and asked[0][0] == "tur" and asked[0][2:] == (3, "hocr", 100)
    assert ("Yuklenen" if answer else "Örnek") in page_text(out, 0)


@needs_tesseract
def test_works_when_tesseract_is_not_on_path(tmp_path, monkeypatch):
    """The installed app's bundled Tesseract is never on PATH; OCRmyPDF must still find it."""
    import os

    from evrakci.pipeline.ocr.tesseract import find_tesseract

    binary = find_tesseract()
    monkeypatch.setenv("EVRAKCI_TESSERACT", str(binary))
    names = ("tesseract", "tesseract.exe")
    kept = [
        p
        for p in os.environ["PATH"].split(os.pathsep)
        if p and not any(os.path.isfile(os.path.join(p, n)) for n in names)
    ]
    monkeypatch.setenv("PATH", os.pathsep.join(kept))
    out = tmp_path / "o.pdf"
    result = add_text_layer(scan(tmp_path), out)
    assert result.pdfa and "Örnek" in page_text(out, 0)


# -- sensitive areas kept out of the text layer (label-reading design, section 4.2) -------------

SECRET = "Kasımpatı 98765"
PUBLIC = ("Örnek Kayıt Şişli 2026", "Defter Merkez 4321")


def sensitive_scan(folder, rotate=0):
    """Two 300 dpi pages, each with a public line, the secret line at 60 mm and a public
    line; `rotate` turns the first page's /Rotate while it still displays upright."""
    from fakes import a4_300

    folder.mkdir(parents=True, exist_ok=True)
    lines = [(PUBLIC[0], (20, 30)), (SECRET, (20, 60)), (PUBLIC[1], (20, 90))]
    first = a4_300(lines)
    if rotate:
        first = first.rotate(rotate, expand=True)
    src = make_pdf(folder / "hassas.pdf", [first, a4_300(lines)], dpi=300)
    if rotate:
        with pikepdf.open(src, allow_overwriting_input=True) as pdf:
            pdf.pages[0].rotate(rotate, relative=True)
            pdf.save(src)
    return src


SECRET_BOX = (0, round(60 / 25.4 * 300) - 10, 2480, round(60 / 25.4 * 300) + 110)  # 300 dpi px


def words(text):
    return set(text.split())


def pdftotext(path, page):
    import shutil
    import subprocess

    if shutil.which("pdftotext") is None:
        return page_text(path, page - 1)
    # pdftotext writes Latin-1 unless told otherwise; Turkish letters then break a UTF-8 read.
    out = subprocess.run(["pdftotext", "-enc", "UTF-8", "-f", str(page), "-l", str(page),
                          str(path), "-"], capture_output=True, check=True).stdout
    return out.decode("utf-8", errors="replace")


def render_gray(path, index):
    from evrakci.pipeline.render import render_page

    return render_page(path, index, dpi=72)


def assert_secret_out(path, page):
    for text in (pdftotext(path, page), page_text(path, page - 1)):
        assert "98765" not in text and "Kasımpatı" not in text and "Kas" not in text
        for line in PUBLIC:  # every other word is kept
            assert line.split()[-1] in text and line.split()[1] in text


def assert_page_withheld(path, page, result):
    """The safe fallback (Tesseract 4 cannot graft): the page has no text layer at all, so no
    secret and no public word is left in it, and the result lists the page as withheld."""
    assert result.withheld == (page - 1,)
    for text in (pdftotext(path, page), page_text(path, page - 1)):
        assert text.strip() == "" and "98765" not in text and "Kasımpatı" not in text


@needs_tesseract
@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
def test_blanked_area_is_left_out_and_the_rest_kept(tmp_path, rotate):
    from PIL import ImageChops

    src = sensitive_scan(tmp_path, rotate)
    plain = add_text_layer(src, tmp_path / "duz.pdf")
    assert "98765" in page_text(plain.path, 0)  # the secret is readable without blanking
    out = tmp_path / "çıktı.pdf"
    result = add_text_layer(src, out, blank={0: [SECRET_BOX]})
    assert result.pdfa and result.path == out
    with pikepdf.open(out) as pdf:
        assert pdf.open_metadata().pdfa_status == "2B"
    if GRAFT_EXPECTED:
        assert result.withheld == ()
        assert_secret_out(out, 1)
    else:  # Tesseract 4: the graft is impossible, so the page is withheld whole
        assert_page_withheld(out, 1, result)
    assert "98765" in page_text(out, 1)  # page 2 was not blanked
    for index in (0, 1):  # the page images are unchanged
        assert ImageChops.difference(render_gray(src, index), render_gray(out, index)) \
            .getbbox() is None


@needs_tesseract
def test_page_without_its_area_gets_no_text_layer(tmp_path):
    src = sensitive_scan(tmp_path)
    out = tmp_path / "o.pdf"
    result = add_text_layer(src, out, blank={0: None})
    assert result.withheld == ()  # meant: the export lists it as "Hassas alan bulunamadı"
    assert page_text(out, 0).strip() == "" and pdftotext(out, 1).strip() == ""
    assert "98765" in page_text(out, 1) and PUBLIC[0].split()[-1] in page_text(out, 1)


@needs_tesseract
def test_failed_graft_withholds_the_page_never_the_full_text(tmp_path, monkeypatch):
    from evrakci.pipeline.ocr import textlayer

    def broken(*args, **kwargs):
        raise RuntimeError("bozuk")

    monkeypatch.setattr(textlayer, "_graft", broken)
    out = tmp_path / "o.pdf"
    result = add_text_layer(sensitive_scan(tmp_path), out, blank={0: [SECRET_BOX]})
    assert result.withheld == (0,)
    assert page_text(out, 0).strip() == ""
    assert "98765" in page_text(out, 1)


@needs_tesseract
def test_misplaced_paint_withholds_the_page(tmp_path, monkeypatch):
    from evrakci.pipeline.ocr import textlayer

    monkeypatch.setattr(textlayer, "_to_user", lambda page, box: (0.0, 0.0, 1.0, 1.0))
    out = tmp_path / "o.pdf"
    result = add_text_layer(sensitive_scan(tmp_path), out, blank={0: [SECRET_BOX]})
    assert result.withheld == (0,) and page_text(out, 0).strip() == ""


@needs_tesseract
def test_text_left_after_withholding_writes_nothing(tmp_path, monkeypatch):
    from evrakci.pipeline.ocr import textlayer

    monkeypatch.setattr(textlayer, "_strip_page", lambda pdf, page: None)  # nothing removed
    out = tmp_path / "o.pdf"
    with pytest.raises(EngineUnavailable, match="Hassas alan"):
        add_text_layer(sensitive_scan(tmp_path), out, blank={0: None})
    assert not out.exists()


@needs_tesseract
def test_blanking_with_pdfa_fallback(tmp_path, monkeypatch):
    real = ocrmypdf.ocr

    def no_pdfa(*args, **kwargs):
        if kwargs["output_type"].startswith("pdfa"):
            return ocrmypdf.ExitCode.pdfa_conversion_failed
        return real(*args, **kwargs)

    monkeypatch.setattr(ocrmypdf, "ocr", no_pdfa)
    out = tmp_path / "o.pdf"
    result = add_text_layer(sensitive_scan(tmp_path), out, blank={0: [SECRET_BOX]})
    assert not result.pdfa and "PDF/A" in result.note
    if GRAFT_EXPECTED:
        assert result.withheld == ()
        assert_secret_out(out, 1)
    else:  # Tesseract 4: the page is withheld whole, the PDF/A fallback is unchanged
        assert_page_withheld(out, 1, result)


def test_empty_blank_changes_nothing(tmp_path, monkeypatch):
    from evrakci.pipeline.ocr import textlayer

    calls = []
    monkeypatch.setattr(textlayer, "find_tesseract", lambda: tmp_path)
    monkeypatch.setattr(textlayer, "_add_layer", lambda *args: calls.append(args) or "sonuç")
    assert add_text_layer(tmp_path / "a.pdf", tmp_path / "b.pdf", blank={}) == "sonuç"
    assert calls[0][1] == tmp_path / "b.pdf"


@needs_tesseract
def test_born_digital_text_in_the_area_costs_the_page_its_text(tmp_path):
    src = sensitive_scan(tmp_path)
    # visible digital text inside the area (60 mm from the top, 100 mm from the left)
    add_text(src, "ZEMHERI 55555", 283, 842 - 64 / 25.4 * 72, invisible=False)
    assert "55555" in page_text(src, 0)
    out = tmp_path / "o.pdf"
    result = add_text_layer(src, out, blank={0: [SECRET_BOX]})
    assert result.withheld == (0,)
    for text in (page_text(out, 0), pdftotext(out, 1)):
        assert "55555" not in text and "ZEMHERI" not in text and "98765" not in text
    assert "98765" in page_text(out, 1)


def test_strip_text_removes_hidden_and_visible_text_but_not_the_image(tmp_path):
    from PIL import ImageChops

    src = add_text(sensitive_scan(tmp_path), "ZEMHERI 55555", 72, 600, invisible=True)
    before = render_gray(src, 0)
    from evrakci.pipeline.ocr.textlayer import strip_text, text_in_areas

    assert text_in_areas(src, {0: None}) == [0]
    strip_text(src, [0])
    assert page_text(src, 0).strip() == "" and text_in_areas(src, {0: None}) == []
    assert ImageChops.difference(before, render_gray(src, 0)).getbbox() is None
