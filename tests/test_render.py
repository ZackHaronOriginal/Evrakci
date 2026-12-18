import pikepdf
from fakes import make_pdf, text_page
from PIL import Image

from evrakci.pipeline.render import mm_box_to_pixels, render_page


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


def test_a_scan_tagged_96_dpi_is_marked_as_oversampled(tmp_path):
    """Phone and copier scans often store a 300 dpi image tagged 96 dpi: the page then claims
    to be about 656 x 928 mm, and 300 dpi renders its text three times too large."""
    from fakes import a4_300, make_pdf

    from evrakci.pipeline.render import OVERSAMPLED, PageRenderer, render_page

    pdf = make_pdf(tmp_path / "s.pdf", [a4_300([("Kayıt", (20, 28))])], dpi=96)
    image = render_page(pdf, 0)
    assert abs(image.info[OVERSAMPLED] - 300 / 96) < 0.05
    with PageRenderer(pdf) as pages:
        assert abs(pages.render(0).info[OVERSAMPLED] - 300 / 96) < 0.05
    assert image.crop((0, 0, 100, 100)).info[OVERSAMPLED] == image.info[OVERSAMPLED]


def test_true_page_sizes_are_not_marked(tmp_path):
    from fakes import a4_300, make_pdf

    from evrakci.pipeline.render import OVERSAMPLED, render_page

    a4 = make_pdf(tmp_path / "a4.pdf", [a4_300([("Kayıt", (20, 28))])], dpi=300)
    assert OVERSAMPLED not in render_page(a4, 0).info
    low = Image.new("L", (800, 1130), 255)  # a real 96 dpi scan of an A4 page
    assert OVERSAMPLED not in render_page(make_pdf(tmp_path / "low.pdf", [low], dpi=96), 0).info
