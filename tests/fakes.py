"""Synthetic pages and PDFs for tests. Never use real documents."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

from evrakci.pipeline.analyze import PageInfo
from evrakci.pipeline.job import Batch, Job, page_id
from evrakci.pipeline.separator import render_separator_image

DPI = 100
A4 = (827, 1169)  # A4 at 100 dpi


def text_page(label: str = "") -> Image.Image:
    """A white page with dark blocks that look like lines of text."""
    page = Image.new("L", A4, 255)
    draw = ImageDraw.Draw(page)
    for row in range(12):
        top = 150 + row * 60
        draw.rectangle((100, top, 700 - (row % 3) * 80, top + 14), fill=30)
    if label:
        draw.text((100, 100), label, fill=0)
    return page


def empty_page(speckles: int = 30) -> Image.Image:
    """A white page with a few 1-px dots, like scanner dust."""
    page = Image.new("L", A4, 255)
    for i in range(speckles):
        page.putpixel(((i * 97) % A4[0], (i * 211) % A4[1]), 0)
    return page


def a5_page() -> Image.Image:
    """A5 portrait (148 x 210 mm) at 100 dpi, with text-like blocks."""
    page = Image.new("L", (583, 827), 255)
    draw = ImageDraw.Draw(page)
    for row in range(8):
        top = 100 + row * 60
        draw.rectangle((80, top, 500 - (row % 3) * 60, top + 14), fill=30)
    return page


def landscape_page() -> Image.Image:
    """An A4 page scanned sideways (297 x 210 mm)."""
    return text_page().rotate(90, expand=True, fillcolor=255)


def qr_page(scale: float = 1.0, angle: float = 0.0) -> Image.Image:
    """A separator page, optionally shrunk and rotated like a poor photocopy."""
    image = render_separator_image(dpi=DPI)
    if scale != 1.0:
        small = image.resize((round(A4[0] * scale), round(A4[1] * scale)))
        image = Image.new("L", A4, 255)
        image.paste(small, ((A4[0] - small.width) // 2, (A4[1] - small.height) // 2))
    if angle:
        image = image.rotate(angle, fillcolor=255)
    return image


def make_pdf(path: Path, pages: list[Image.Image], dpi: int = DPI) -> Path:
    path = Path(path)
    pages[0].save(path, save_all=True, append_images=pages[1:], resolution=dpi)
    return path


def a4_300(lines: list[tuple[str, tuple[float, float]]]) -> Image.Image:
    """A 300 dpi A4 page with text lines placed at (x, y) millimetres."""
    page = Image.new("L", (2480, 3508), 255)
    for text, (x_mm, y_mm) in lines:
        page.paste(render_line(text, 60), (round(x_mm / 25.4 * 300), round(y_mm / 25.4 * 300)))
    return page


_KINDS = {
    "p": PageInfo(0.05, False),
    "e": PageInfo(0.0, False),
    "q": PageInfo(0.02, True),
}


def job_from_kinds(spec: dict[str, str]) -> Job:
    """A job built without PDFs. Kinds per page: p text, e empty, q QR."""
    job = Job(id="test", name="test")
    for batch_id, kinds in spec.items():
        job.batches.append(Batch(batch_id, f"{batch_id}.pdf", len(kinds)))
        for index, kind in enumerate(kinds):
            job.pages[page_id(batch_id, index)] = _KINDS[kind]
    return job


def render_line(text: str, size: int = 40) -> Image.Image:
    """One line of text on white, like a cropped field."""
    from PIL import ImageFont

    from evrakci.pipeline.ocr.synthetic import find_font

    font = ImageFont.truetype(str(find_font()), size)  # DejaVu on Linux, Arial on Windows
    left, top, right, bottom = font.getbbox(text)
    image = Image.new("L", (right - left + 40, bottom - top + 40), 255)
    ImageDraw.Draw(image).text((20 - left, 20 - top), text, fill=0, font=font)
    return image


def a4_with(image: Image.Image, at_mm: tuple[float, float]) -> Image.Image:
    """Paste `image` onto a 100 dpi A4 page at the given position in millimetres."""
    page = Image.new("L", A4, 255)
    page.paste(image, (round(at_mm[0] / 25.4 * DPI), round(at_mm[1] / 25.4 * DPI)))
    return page


def page_text(path: Path, index: int) -> str:
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(str(path))
    try:
        page = pdf[index]
        try:
            return page.get_textpage().get_text_range()
        finally:
            page.close()
    finally:
        pdf.close()


def without_sizes(data: dict) -> dict:
    """A job dict as an older program wrote it: no page sizes."""
    for page in data["pages"].values():
        page.pop("width_mm", None)
        page.pop("height_mm", None)
    return data


def add_text(path, text, x_pt, y_pt, invisible, page=0):
    """Text drawn on a page: invisible like a scanner's hidden layer, or visible."""
    import pikepdf

    with pikepdf.open(path, allow_overwriting_input=True) as pdf:
        target = pikepdf.Page(pdf.pages[page])
        font = pdf.make_indirect(pikepdf.Dictionary(
            Type=pikepdf.Name.Font, Subtype=pikepdf.Name.Type1, BaseFont=pikepdf.Name.Helvetica))
        name = target.add_resource(font, pikepdf.Name.Font, prefix="F")
        mode = 3 if invisible else 0
        target.contents_add(pdf.make_stream(
            f"BT {name} 14 Tf {mode} Tr {x_pt} {y_pt} Td ({text}) Tj ET".encode()))
        pdf.save(path)
    return path
