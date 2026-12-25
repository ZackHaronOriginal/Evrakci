from concurrent.futures import ThreadPoolExecutor

import pikepdf
import pypdfium2 as pdfium
import pytest
from fakes import make_pdf, text_page
from PIL import Image

from evrakci.pipeline.pdfium_lock import PDFIUM_LOCK
from evrakci.pipeline.render import OpenPages, _plain_grey_scan, mm_box_to_pixels, render_page


def test_rotation_applied(tmp_path):
    pdf = make_pdf(tmp_path / "a.pdf", [text_page()])
    upright = render_page(pdf, 0)
    turned = render_page(pdf, 0, rotation=90)
    assert upright.width < upright.height and turned.width > turned.height
    assert upright.mode == "L" and abs(upright.width - 2480) <= 2


def test_pdf_rotate_plus_user_rotation(tmp_path):
    pdf = make_pdf(tmp_path / "a.pdf", [text_page()])
    with pikepdf.open(pdf, allow_overwriting_input=True) as doc:
        doc.pages[0].rotate(90, relative=False)
        doc.save(pdf)
    assert render_page(pdf, 0).width > render_page(pdf, 0).height
    both = render_page(pdf, 0, rotation=90)  # 90 + 90 = upside down portrait
    assert both.width < both.height


def test_box_clipped():
    assert mm_box_to_pixels((200.0, 280.0, 250.0, 320.0), (2480, 3508)) == (2362, 3307, 2480, 3508)
    assert mm_box_to_pixels((10.0, 10.0, 20.0, 20.0), (2480, 3508)) == (118, 118, 236, 236)


def test_box_outside_is_none():
    assert mm_box_to_pixels((220.0, 10.0, 250.0, 20.0), (2480, 3508)) is None


def test_a_scan_tagged_96_dpi_renders_at_its_paper_size(tmp_path):
    """Phone and copier scans often store a 300 dpi image tagged 96 dpi: the page then claims
    to be about 656 x 928 mm. It is rendered as the A4 page it is, so millimetres are right."""
    from fakes import a4_300, make_pdf

    from evrakci.pipeline.render import OVERSAMPLED, PageRenderer, render_page

    scan = a4_300([("Kayıt", (20, 28))])
    pdf = make_pdf(tmp_path / "s.pdf", [scan], dpi=96)
    image = render_page(pdf, 0)
    assert all(abs(a - b) <= 2 for a, b in zip(image.size, scan.size, strict=True))
    assert OVERSAMPLED not in image.info
    box = mm_box_to_pixels((18, 26, 60, 36), image.size)
    assert image.crop(box).getextrema()[0] < 100  # the word is where its millimetres say
    with PageRenderer(pdf) as pages:
        assert pages.render(0).size == image.size
        assert abs(pages.paper_scale(0) - 96 / 300) < 0.01
    half = render_page(pdf, 0, dpi=150)
    assert abs(half.width - image.width / 2) <= 2


def test_a_long_page_of_unknown_paper_size_is_marked_as_oversampled(tmp_path):
    from fakes import make_pdf

    from evrakci.pipeline.render import OVERSAMPLED, render_page

    plan = Image.new("L", (3300, 4700), 255)  # a 200 dpi plan, about 420 x 597 mm
    image = render_page(make_pdf(tmp_path / "plan.pdf", [plan], dpi=200), 0)
    assert abs(image.info[OVERSAMPLED] - 1.5) < 0.05
    assert image.crop((0, 0, 100, 100)).info[OVERSAMPLED] == image.info[OVERSAMPLED]


def test_true_page_sizes_are_not_marked(tmp_path):
    from fakes import a4_300, make_pdf

    from evrakci.pipeline.render import OVERSAMPLED, render_page

    a4 = make_pdf(tmp_path / "a4.pdf", [a4_300([("Kayıt", (20, 28))])], dpi=300)
    assert OVERSAMPLED not in render_page(a4, 0).info
    low = Image.new("L", (800, 1130), 255)  # a real 96 dpi scan of an A4 page
    assert OVERSAMPLED not in render_page(make_pdf(tmp_path / "low.pdf", [low], dpi=96), 0).info


def _scan(mode: str) -> Image.Image:
    """A noisy made-up scan with lines on it, 200 dpi."""
    noise = Image.effect_noise((1654, 2339), 60).point(lambda v: min(255, v + 90))
    for y in range(100, 2200, 90):
        noise.paste(20, (150, y, 150 + (y * 7) % 1200, y + 26))
    if mode == "RGB":
        return Image.merge("RGB", [noise, noise.point(lambda v: v * 2 // 3), noise])
    return noise.convert(mode)


@pytest.mark.parametrize("mode, quick", [("L", True), ("RGB", False), ("1", False)])
@pytest.mark.parametrize("dpi", [300, 97])
def test_a_grey_scan_is_rendered_quickly_with_the_same_pixels(tmp_path, mode, quick, dpi):
    path = tmp_path / "scan.pdf"
    _scan(mode).save(path, resolution=200)
    with PDFIUM_LOCK:
        pdf = pdfium.PdfDocument(str(path))
        page = pdf[0]
        plain = page.render(scale=dpi / 72, grayscale=True).to_pil().convert("L")
        assert _plain_grey_scan(page) is quick
        page.close()
        pdf.close()
    image = render_page(path, 0, dpi=dpi)
    assert image.mode == "L" and image.size == plain.size
    assert image.tobytes() == plain.tobytes()


def test_a_grey_scan_with_text_on_it_keeps_the_plain_grey_way(tmp_path):
    """Letters are smoothed differently in colour: only pages of pictures go the quick way."""
    path = tmp_path / "scan.pdf"
    _scan("L").save(path, resolution=200)
    with pikepdf.open(path, allow_overwriting_input=True) as pdf:
        page = pdf.pages[0]
        page.contents_add(b"BT /F1 40 Tf 60 400 Td (Deneme) Tj ET")
        page.Resources.Font = pikepdf.Dictionary(F1=pikepdf.Dictionary(
            Type=pikepdf.Name.Font, Subtype=pikepdf.Name.Type1,
            BaseFont=pikepdf.Name.Helvetica))
        pdf.save(path)
    with PDFIUM_LOCK:
        pdf = pdfium.PdfDocument(str(path))
        page = pdf[0]
        plain = page.render(scale=300 / 72, grayscale=True).to_pil().convert("L")
        assert not _plain_grey_scan(page)
        page.close()
        pdf.close()
    assert render_page(path, 0).tobytes() == plain.tobytes()


def test_open_pages_renders_like_render_page_and_keeps_a_few_files_open(tmp_path):
    paths = [make_pdf(tmp_path / f"{n}.pdf", [text_page(f"{n} {k}") for k in range(2)])
             for n in range(OpenPages.KEPT + 2)]
    with OpenPages() as pages:
        for index in (1, 0):
            for path in paths:
                assert (pages.render(path, index, 90, 60).tobytes()
                        == render_page(path, index, 90, 60).tobytes())
        assert len(pages._open) == OpenPages.KEPT
        with pytest.raises((OSError, pdfium.PdfiumError)):
            pages.render(tmp_path / "missing.pdf", 0)
    assert not pages._open


def test_open_pages_opens_the_pdfs_anew_now_and_then(tmp_path, monkeypatch):
    """PDFium keeps every scan it has rendered while a PDF is open: 2 GB on 2,600 pages."""
    path = make_pdf(tmp_path / "a.pdf", [text_page(), text_page("B")])
    monkeypatch.setattr(OpenPages, "ANEW_AFTER", 4)
    opened = []
    with OpenPages() as pages:
        for n in range(9):
            pages.render(path, n % 2, dpi=20)
            opened.append(pages._open[path])
    assert [opened.index(pdf) for pdf in opened] == [0, 0, 0, 0, 4, 4, 4, 4, 8]


def test_open_pages_from_many_threads(tmp_path):
    path = make_pdf(tmp_path / "a.pdf", [text_page(str(n)) for n in range(6)])
    alone = [render_page(path, n, dpi=60).tobytes() for n in range(6)]
    with OpenPages() as pages, ThreadPoolExecutor(4) as pool:
        found = list(pool.map(lambda n: pages.render(path, n % 6, dpi=60).tobytes(), range(24)))
    assert found == alone * 4
