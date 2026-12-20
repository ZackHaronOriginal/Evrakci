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
