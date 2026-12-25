from fakes import render_line
from PIL import Image

from evrakci.pipeline.ocr.preprocess import (
    OCR_BORDER,
    OCR_LINE_PX,
    OCR_MAX_SCALE,
    binarize,
    estimate_skew,
    fit_for_ocr,
    line_height,
    prepare_region,
)


def test_estimate_skew_of_rotated_line():
    image = Image.new("L", (900, 300), 255)
    image.paste(render_line("Örnek Kayıt Şişli Çağrı 2026", 40), (40, 100))
    rotated = image.rotate(2.0, fillcolor=255, expand=False)
    assert abs(estimate_skew(rotated) - 2.0) < 0.4


def test_binarize_is_two_level():
    image = render_line("Kayıt", 40).point(lambda v: 60 if v < 128 else 230)
    assert set(binarize(image).tobytes()) <= {0, 255}


def test_prepare_region_keeps_size_when_straight():
    image = render_line("Kayıt 2026", 40)
    assert prepare_region(image).size == image.size


def test_line_height_is_the_ink_height_of_a_line():
    image = render_line("Kayıt Şişli 2026", 40)
    assert 25 <= line_height(image) <= 45


def _block(*sizes: int) -> Image.Image:
    block = Image.new("L", (900, 400), 255)
    top = 20
    for size in sizes:
        line = render_line("Kayıt 2026", size)
        block.paste(line, (20, top))
        top += line.height
    return block


def test_line_height_takes_the_middle_line_of_a_block():
    small, middle, large = (line_height(_block(size)) for size in (30, 40, 50))
    assert small < middle < large
    assert line_height(_block(30, 40, 50)) == middle


def test_line_height_of_a_blank_crop_is_none():
    assert line_height(Image.new("L", (300, 60), 255)) is None


def test_fit_for_ocr_scales_small_lines_up_and_adds_a_border():
    image = render_line("Kayıt 2026", 12)
    fitted = fit_for_ocr(image)
    scale = (fitted.width - 2 * OCR_BORDER) / image.width
    assert abs(scale - OCR_LINE_PX / line_height(image)) < 0.05
    assert fitted.getpixel((0, 0)) == 255


def test_fit_for_ocr_leaves_large_lines_at_their_size():
    image = render_line("Kayıt 2026", 60)
    fitted = fit_for_ocr(image)
    assert fitted.size == (image.width + 2 * OCR_BORDER, image.height + 2 * OCR_BORDER)


def test_fit_for_ocr_limits_the_scale():
    image = render_line("Kayıt 2026", 3)
    fitted = fit_for_ocr(image)
    assert fitted.width - 2 * OCR_BORDER <= image.width * OCR_MAX_SCALE


def test_fit_for_ocr_of_a_blank_crop_only_adds_the_border():
    fitted = fit_for_ocr(Image.new("L", (300, 60), 255))
    assert fitted.size == (300 + 2 * OCR_BORDER, 60 + 2 * OCR_BORDER)


def test_line_height_ignores_empty_width_and_split_off_accents():
    line = render_line("Çağrı Ticaret", 60)
    wide = Image.new("L", (1831, line.height), 255)
    wide.paste(line, (60, 0))
    assert line_height(wide) == line_height(line) >= 45


def test_a_box_on_white_paper_is_not_whitened():
    from evrakci.pipeline.ocr.preprocess import whiten

    img = Image.new("L", (200, 40), 255)
    img.paste(0, (10, 10, 60, 30))
    assert whiten(img) is img


def test_a_box_on_a_grey_screen_becomes_black_on_white():
    import random

    from evrakci.pipeline.ocr.preprocess import whiten

    rng = random.Random(0)
    img = Image.new("L", (200, 40))
    img.putdata([rng.randint(196, 240) for _ in range(200 * 40)])  # dithered grey
    img.paste(15, (10, 10, 60, 30))  # ink
    out = whiten(img)
    assert out.getpixel((30, 20)) == 0 and out.getpixel((150, 5)) == 255
    assert set(out.getdata()) == {0, 255}


def test_line_height_counts_the_ink_of_each_row_exactly():
    """The rows were once summed one byte at a time: the heights must stay the same."""
    from evrakci.pipeline.ocr.preprocess import line_height

    image = Image.new("L", (300, 200), 255)
    for top, tall in ((20, 24), (70, 24), (120, 18), (160, 2)):
        image.paste(0, (30, top, 260, top + tall))
    assert line_height(image) == 24
    assert line_height(Image.new("L", (30, 20), 255)) is None
