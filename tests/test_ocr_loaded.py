"""Tesseract kept loaded (evrakci-reader): what it reads, and what happens when it fails."""

import os
import sys
import textwrap
import threading

import pytest
from PIL import Image, ImageDraw, ImageFont

from evrakci.pipeline.ocr import loaded
from evrakci.pipeline.ocr.loaded import LoadedReaders, reader_beside
from evrakci.pipeline.ocr.tesseract import TesseractEngine, find_tesseract, tessdata_best_dir

# Answers each request with "<number of this request> <psm> <width>x<height> <first pixel>".
FAKE = """\
    import sys
    count = 0
    while line := sys.stdin.buffer.readline():
        form = line.split()[0].decode()
        psm, dpi, width, height, channels = map(int, line.split()[1:])
        data = sys.stdin.buffer.read(width * height * channels)
        count += 1
        if psm == 9:
            sys.exit(1)
        if psm == 8:
            print("failed", flush=True)
            continue
        table = f"{count} {psm} {width}x{height} {data[0]}".encode()
        if form != "tsv" or dpi != 300:
            table += f" {form} {dpi}".encode()
        sys.stdout.buffer.write(b"ok %d\\n" % len(table) + table)
        sys.stdout.buffer.flush()
"""
PAGE = Image.new("L", (30, 20), 7)


@pytest.fixture
def fake(tmp_path):
    script = tmp_path / "reader.py"
    script.write_text(textwrap.dedent(FAKE), encoding="utf-8")
    readers = LoadedReaders()

    def read(image=PAGE, psm=6, *more):
        return readers.read([sys.executable, str(script), *more], image, psm, 60, {})

    read.readers = readers
    yield read
    loaded._close_all(readers._free)


def test_one_program_reads_page_after_page(fake):
    assert fake() == b"1 6 30x20 7"
    assert fake(Image.new("RGB", (3, 2), (5, 6, 7)), 3) == b"2 3 3x2 5"
    assert len(fake.readers._free) == 1


def test_a_page_can_be_asked_for_as_hocr(tmp_path):
    script = tmp_path / "reader.py"
    script.write_text(textwrap.dedent(FAKE), encoding="utf-8")
    readers = LoadedReaders()
    command = [sys.executable, str(script)]
    assert readers.read(command, PAGE, 3, 60, {}, "hocr", 200) == b"1 3 30x20 7 hocr 200"
    loaded._close_all(readers._free)


def test_pages_read_at_once_have_a_program_each(fake):
    together = threading.Barrier(3)
    found = []

    def one():
        together.wait()
        found.append(fake(Image.new("L", (3000, 3000), 1)))

    threads = [threading.Thread(target=one) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert None not in found and 1 <= len(fake.readers._free) <= 3


@pytest.mark.parametrize("psm", [8, 9])
def test_a_page_it_cannot_read_is_left_to_tesseract(fake, psm):
    fake()
    assert fake(psm=psm) is None
    assert not fake.readers._free  # that program is not used again
    assert fake() == b"1 6 30x20 7"


def test_other_images_and_a_missing_program_are_left_to_tesseract(fake, tmp_path):
    assert fake(Image.new("1", (9, 9))) is None
    assert LoadedReaders().read([str(tmp_path / "none")], PAGE, 6, 60, {}) is None


def test_another_tesseract_or_language_data_starts_a_new_program(fake):
    fake()
    assert fake(PAGE, 6, "other data").startswith(b"1 ")
    assert len(fake.readers._free) == 1


def test_a_program_nobody_uses_is_closed(fake, monkeypatch):
    fake()
    process = fake.readers._free[0]._process
    fake.readers.close_idle()
    assert process.poll() is None  # used a moment ago
    monkeypatch.setattr(loaded, "IDLE_SECONDS", 0)
    fake.readers.close_idle()
    assert process.poll() is not None and not fake.readers._free


def test_a_program_that_hangs_is_stopped(tmp_path):
    script = tmp_path / "hang.py"
    script.write_text("import time\ntime.sleep(60)\n", encoding="utf-8")
    assert LoadedReaders().read([sys.executable, str(script)], PAGE, 6, 0.5, {}) is None


def test_the_reader_is_looked_for_beside_tesseract(tmp_path):
    for suffix in ("", ".exe"):
        program = tmp_path / f"tesseract{suffix}"
        assert reader_beside(program) is None
        (tmp_path / f"evrakci-reader{suffix}").touch()
        assert reader_beside(program) == tmp_path / f"evrakci-reader{suffix}"


def test_the_loaded_reader_reads_what_tesseract_reads(monkeypatch):
    """Page after page, in different modes: nothing of one page may change the next."""
    if find_tesseract() is None or reader_beside(find_tesseract()) is None:
        pytest.skip("no evrakci-reader beside this Tesseract")
    engine = TesseractEngine("tur", tessdata_dir=tessdata_best_dir())
    if engine.available():
        pytest.skip(engine.available())
    font = ImageFont.load_default(size=44)
    images = []
    for n in range(3):
        image = Image.new("L", (1300, 420), 255)
        for row, text in enumerate((f"Sicil No: {4711 + n * 13}", "Deneme Limited", "12.05.2024")):
            ImageDraw.Draw(image).text((40, 40 + 110 * row), text, fill=0, font=font)
        images.append(image)
    images.append(Image.new("L", (200, 100), 255))  # nothing on it
    asked = [(image, psm) for psm in (6, 3, 11) for image in images]
    kept = [engine._run(image, psm) for image, psm in asked]
    assert engine._loaded._free and any(kept)
    monkeypatch.setattr("evrakci.pipeline.ocr.tesseract.reader_beside", lambda path: None)
    assert kept == [engine._run(image, psm) for image, psm in asked]


def test_reading_goes_on_when_the_reader_program_is_broken(tmp_path, monkeypatch):
    if os.name == "nt" or find_tesseract() is None:
        pytest.skip("needs a Tesseract that can be linked to")
    engine = TesseractEngine("tur", tessdata_dir=tessdata_best_dir())
    if engine.available():
        pytest.skip(engine.available())
    broken = tmp_path / "evrakci-reader"
    broken.write_text("#!/bin/sh\nexit 1\n")
    broken.chmod(0o755)
    monkeypatch.setattr("evrakci.pipeline.ocr.tesseract.reader_beside", lambda path: broken)
    image = Image.new("L", (700, 120), 255)
    font = ImageFont.load_default(size=48)
    ImageDraw.Draw(image).text((30, 30), "Deneme 4711", fill=0, font=font)
    assert "4711" in " ".join(word.text for word in engine._run(image, 6))
