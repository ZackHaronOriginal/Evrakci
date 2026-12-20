"""The paper size of scans whose file states a wrong resolution."""

import pypdfium2 as pdfium
import pytest
from fakes import make_pdf
from PIL import Image

from evrakci.pipeline.analyze import analyze_pdf, read_page_sizes
from evrakci.pipeline.papersize import paper_scale


@pytest.mark.parametrize(("pixels", "tag", "paper_mm"), [
    ((2480, 3508), 96, (210, 297)),  # A4 at 300 dpi tagged 96
    ((1654, 2339), 96, (210, 297)),  # A4 at 200 dpi tagged 96
    ((1654, 2339), 72, (210, 297)),
    ((3508, 2480), 96, (297, 210)),  # sideways
    ((2500, 3250), 96, (211.7, 275.2)),  # a cropped page: 300 dpi
    ((2150, 1700), 96, (182, 143.9)),  # half a page, claiming 569 x 450 mm
    ((1200, 1250), 96, (101.6, 105.8)),  # a slip of paper, claiming 317 x 331 mm
    ((4960, 7016), 96, (210, 297)),  # A4 at 600 dpi
    ((2480, 3508), 300, (210, 297)),  # right tags are believed
    ((794, 1123), 96, (210, 297)),
    ((1123, 1587), 96, (297, 420)),  # A3, a low resolution but a real size
    ((3300, 4700), 200, (419, 597)),  # a real plan
])
def test_paper_size(tmp_path, pixels, tag, paper_mm):
    pdf = make_pdf(tmp_path / "s.pdf", [Image.new("L", pixels, 255)], dpi=tag)
    assert read_page_sizes(pdf)[0] == pytest.approx(paper_mm, abs=1.0)
    info = analyze_pdf(pdf)[0]
    assert (info.width_mm, info.height_mm) == read_page_sizes(pdf)[0]


def test_a_large_page_that_is_not_one_picture_keeps_its_size(tmp_path):
    document = pdfium.PdfDocument.new()
    page = document.new_page(1800, 2500)
    assert paper_scale(page) == 1.0
