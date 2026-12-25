import os
from pathlib import Path

import pytest
from conftest import needs_tesseract
from fakes import render_line
from PIL import Image, ImageFilter

from evrakci.pipeline.ocr.tesseract import TesseractEngine


@needs_tesseract
def test_reads_turkish_region():
    reading = TesseractEngine().read_region(render_line("İSTANBUL Şişli Çağrı Öğün ığdır"))
    assert reading.text == "İSTANBUL Şişli Çağrı Öğün ığdır" and reading.confidence > 0.5


@needs_tesseract
def test_page_words_have_boxes():
    words = TesseractEngine().read_page(render_line("Kayıt 2026"))
    assert [w.text for w in words] == ["Kayıt", "2026"]
    assert all(w.box[2] > w.box[0] and w.box[3] > w.box[1] for w in words)


def test_missing_language_reported(tmp_path):
    assert "dil" in (TesseractEngine(lang="tur", tessdata_dir=tmp_path).available() or "")


@needs_tesseract
def test_separate_tessdata_folder_with_only_the_language_file(tmp_path):
    import shutil

    from evrakci.pipeline.ocr.tesseract import system_tessdata

    shutil.copy(system_tessdata() / "tur.traineddata", tmp_path / "tur.traineddata")
    reading = TesseractEngine(tessdata_dir=tmp_path).read_region(render_line("Kayıt Şişli 2026"))
    assert reading.text == "Kayıt Şişli 2026"


def test_tessdata_best_env(tmp_path, monkeypatch):
    from evrakci.pipeline.ocr.tesseract import tessdata_best_dir

    monkeypatch.setenv("EVRAKCI_TESSDATA_BEST", str(tmp_path))
    assert tessdata_best_dir() == tmp_path


def test_tur_best_checksum_checked(tmp_path, monkeypatch):
    from evrakci.pipeline.ocr.tesseract import TUR_BEST_SHA256, verify_tur_best

    (tmp_path / "tur.traineddata").write_bytes(b"truncated")
    assert len(TUR_BEST_SHA256) == 64 and verify_tur_best(tmp_path) is False
    assert (tmp_path / "tur.traineddata").exists()  # not the app's own folder: left alone


@needs_tesseract
def test_prepare_tessdata_copies_configs(tmp_path):
    import shutil

    from evrakci.pipeline.ocr.tesseract import prepare_tessdata, system_tessdata

    shutil.copy(system_tessdata() / "tur.traineddata", tmp_path)
    prepare_tessdata(tmp_path)
    assert (tmp_path / "configs" / "hocr").is_file()


def test_default_falls_back_to_system(tmp_path, monkeypatch):
    from evrakci.pipeline.ocr.tesseract import TessData, default_tessdata

    monkeypatch.setenv("EVRAKCI_TESSDATA_BEST", str(tmp_path / "none"))
    assert default_tessdata() == TessData("tur", None)


def test_default_engine_uses_default_tessdata(tmp_path, monkeypatch):
    from evrakci.pipeline.ocr.tesseract import default_engine

    monkeypatch.setenv("EVRAKCI_TESSDATA_BEST", str(tmp_path / "none"))
    engine = default_engine()
    assert engine.lang == "tur" and engine.tessdata_dir is None


def test_official_variants_have_pinned_checksums():
    from evrakci.pipeline.ocr.tesseract import TESSDATA_VARIANTS

    assert set(TESSDATA_VARIANTS) == {"fast", "standard", "best"}
    for variant in TESSDATA_VARIANTS.values():
        assert len(variant.sha256) == 64 and variant.url.startswith(
            "https://raw.githubusercontent.com/tesseract-ocr/"
        )


def test_variant_dir_and_verification(tmp_path, monkeypatch):
    from evrakci.pipeline.ocr.tesseract import tessdata_dir, verify_tessdata

    monkeypatch.setenv("EVRAKCI_TESSDATA_FAST", str(tmp_path))
    assert tessdata_dir("fast") == tmp_path
    (tmp_path / "tur.traineddata").write_bytes(b"x")
    assert verify_tessdata("fast") is False
    assert (tmp_path / "tur.traineddata").exists()  # a configured folder is never touched


def test_comparison_lists_all_official_variants():
    from evrakci.cli.ocr import all_engines

    names = [engine.name for engine in all_engines()]
    for name in ("tesseract-tur_fast", "tesseract-tur_standard", "tesseract-tur_best"):
        assert name in names


def test_prepare_tessdata_fails_loudly(tmp_path, monkeypatch):
    from evrakci.pipeline.ocr import tesseract
    from evrakci.pipeline.ocr.engine import EngineUnavailable

    monkeypatch.setattr(tesseract, "system_tessdata", lambda: None)
    with pytest.raises(EngineUnavailable, match="ayar dosyaları"):
        tesseract.prepare_tessdata(tmp_path)


@needs_tesseract
def test_system_tessdata_ignores_prefix(tmp_path, monkeypatch):
    from evrakci.pipeline.ocr.tesseract import system_tessdata

    real = system_tessdata()
    monkeypatch.setenv("TESSDATA_PREFIX", str(tmp_path))
    assert system_tessdata() == real


def test_ascii_safe_folder_rules(tmp_path, monkeypatch):
    from evrakci.pipeline.ocr import tesseract
    from evrakci.pipeline.ocr.tesseract import ascii_safe_dir

    plain = tmp_path / "veri"
    plain.mkdir()
    assert ascii_safe_dir(plain, windows=True) == plain  # already ASCII: unchanged
    turkish = tmp_path / "Şükrü"
    turkish.mkdir()
    (turkish / "tur.traineddata").write_bytes(b"x")
    assert ascii_safe_dir(turkish, windows=False) == turkish  # only Windows needs this
    copy_root = tmp_path / "ProgramData"
    copied = ascii_safe_dir(turkish, windows=True, copy_root=copy_root)
    assert str(copied).isascii() and (copied / "tur.traineddata").read_bytes() == b"x"
    # a short name does not do: Tesseract writes it out in full
    short = tmp_path / "SUKRU~1"
    short.mkdir()
    (short / "tur.traineddata").write_bytes(b"x")
    monkeypatch.setattr(tesseract, "_full_path", lambda path: turkish)
    assert ascii_safe_dir(short, windows=True, copy_root=copy_root) == copied


def test_a_data_copy_goes_where_the_full_path_is_ascii(tmp_path, monkeypatch):
    from evrakci.pipeline.ocr.tesseract import ascii_safe_dir

    monkeypatch.delenv("EVRAKCI_ASCII_KOK", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Şükrü" / "Local"))
    (tmp_path / "pd").mkdir()
    monkeypatch.setenv("ProgramData", str(tmp_path / "pd"))
    folder = tmp_path / "Şükrü" / "tessdata"
    folder.mkdir(parents=True)
    (folder / "tur.traineddata").write_bytes(b"x")
    copied = ascii_safe_dir(folder, windows=True)
    assert copied.is_relative_to(tmp_path / "pd")
    assert (copied / "tur.traineddata").read_bytes() == b"x"


def test_iss_installs_to_ascii_folder():
    from pathlib import Path

    iss = (Path(__file__).resolve().parents[1] / "packaging" / "evrakci.iss").read_text(
        encoding="utf-8-sig"
    )
    line = next(line for line in iss.splitlines() if line.startswith("DefaultDirName="))
    assert line.isascii()


def test_ascii_copy_is_atomic_and_follows_content(tmp_path):
    from evrakci.pipeline.ocr.tesseract import ascii_safe_dir

    source = tmp_path / "Şükrü"
    source.mkdir()
    (source / "tur.traineddata").write_bytes(b"one")
    root = tmp_path / "kok"
    (root / "tessdata-yarim.tmp").mkdir(parents=True)  # a copy that was cut off earlier
    first = ascii_safe_dir(source, windows=True, copy_root=root)
    assert (first / "tur.traineddata").read_bytes() == b"one"
    assert ascii_safe_dir(source, windows=True, copy_root=root) == first
    (tmp_path / "indirilen").write_bytes(b"two")  # data downloaded again, put in place
    os.replace(tmp_path / "indirilen", source / "tur.traineddata")
    second = ascii_safe_dir(source, windows=True, copy_root=root)
    assert second != first and (second / "tur.traineddata").read_bytes() == b"two"
    assert not any(
        p.name.endswith(".tmp") and p != root / "tessdata-yarim.tmp" for p in root.iterdir()
    )


def test_ascii_copy_root_override(tmp_path, monkeypatch):
    from evrakci.pipeline.ocr.tesseract import ascii_copy_root

    monkeypatch.setenv("EVRAKCI_ASCII_KOK", str(tmp_path / "x"))
    assert ascii_copy_root() == tmp_path / "x"


def test_ascii_temp_dir(tmp_path):
    from evrakci.pipeline.ocr.textlayer import ascii_temp_dir

    assert ascii_temp_dir(windows=False, current=str(tmp_path / "Şükrü")) is None
    assert ascii_temp_dir(windows=True, current=str(tmp_path)) is None
    chosen = ascii_temp_dir(windows=True, current=str(tmp_path / "Şükrü"), root=tmp_path / "kok")
    assert str(chosen).isascii() and chosen.is_dir()


def test_bundled_hash_cached(tmp_path, monkeypatch):
    from evrakci.pipeline.ocr import tesseract

    path = tmp_path / "tur.traineddata"
    path.write_bytes(b"abc")
    calls = []
    real = tesseract.hashlib.sha256

    def counting(data=b""):
        calls.append(1)
        return real(data)

    monkeypatch.setattr(tesseract.hashlib, "sha256", counting)
    tesseract._file_matches(path, "x")
    tesseract._file_matches(path, "x")
    assert len(calls) == 1


def test_tessdata_folder_from_tesseract_5_output(tmp_path):
    from evrakci.pipeline.ocr.tesseract import tessdata_from_list_langs

    output = 'List of available languages in "/usr/share/tesseract-ocr/5/tessdata/" (3):\neng\n'
    assert tessdata_from_list_langs(output, tmp_path / "tesseract") == Path(
        "/usr/share/tesseract-ocr/5/tessdata/")


def test_tessdata_folder_when_tesseract_4_does_not_print_it(tmp_path):
    # Tesseract 4 (Ubuntu 22.04) prints no folder; look next to the program instead.
    from evrakci.pipeline.ocr.tesseract import tessdata_from_list_langs

    binary = tmp_path / "usr" / "bin" / "tesseract"
    binary.parent.mkdir(parents=True)
    binary.write_text("")
    data = tmp_path / "usr" / "share" / "tesseract-ocr" / "4.00" / "tessdata"
    (data / "configs").mkdir(parents=True)
    (data / "configs" / "hocr").write_text("")
    output = "List of available languages (2):\neng\nosd\n"
    assert tessdata_from_list_langs(output, binary) == data
    assert tessdata_from_list_langs(output, tmp_path / "baska" / "tesseract") is None


def fake_system_tessdata(folder: Path) -> Path:
    (folder / "configs").mkdir(parents=True)
    (folder / "configs" / "hocr").write_text("")
    (folder / "eng.traineddata").write_bytes(b"eng")
    return folder


def test_prepare_tessdata_adds_english_for_tesseract_4(tmp_path, monkeypatch):
    # Tesseract 4 lists no language unless eng.traineddata sits beside tur.traineddata.
    from evrakci.pipeline.ocr import tesseract

    source = fake_system_tessdata(tmp_path / "sistem")
    monkeypatch.setattr(tesseract, "system_tessdata", lambda: source)
    folder = tmp_path / "veri"
    (folder / "configs").mkdir(parents=True)
    (folder / "configs" / "hocr").write_text("")  # configs already there
    tesseract.prepare_tessdata(folder)
    assert (folder / "eng.traineddata").read_bytes() == b"eng"


def test_prepare_tessdata_read_only_folder_with_configs_is_fine(tmp_path, monkeypatch):
    from evrakci.pipeline.ocr import tesseract

    source = fake_system_tessdata(tmp_path / "sistem")
    monkeypatch.setattr(tesseract, "system_tessdata", lambda: source)
    folder = tmp_path / "paket"
    (folder / "configs").mkdir(parents=True)
    (folder / "configs" / "hocr").write_text("")

    def read_only(*args, **kwargs):
        raise PermissionError("salt okunur")

    monkeypatch.setattr(tesseract.shutil, "copy2", read_only)
    tesseract.prepare_tessdata(folder)  # no error: the bundle ships its own eng


def test_prepare_tessdata_looks_for_english_once(tmp_path, monkeypatch):
    from evrakci.pipeline.ocr import tesseract

    calls = []
    source = tmp_path / "sistem"
    (source / "configs").mkdir(parents=True)  # a system folder without eng
    (source / "configs" / "hocr").write_text("")
    monkeypatch.setattr(tesseract, "system_tessdata", lambda: calls.append(1) or source)
    folder = tmp_path / "paket"
    (folder / "configs").mkdir(parents=True)
    (folder / "configs" / "hocr").write_text("")
    for _ in range(3):
        tesseract.prepare_tessdata(folder)
    assert len(calls) == 1


def test_file_hash_sees_a_replaced_file_with_the_same_size_and_time(tmp_path):
    from evrakci.pipeline.ocr.tesseract import _file_hash

    path = tmp_path / "tur.traineddata"
    path.write_bytes(b"one")
    first = _file_hash(path)
    stat = path.stat()
    new = tmp_path / "yeni"
    new.write_bytes(b"two")  # downloaded again: same size, then put in place
    os.replace(new, path)
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))  # coarse clocks: same time
    assert _file_hash(path) != first


def _small_condensed(text: str, height: int) -> Image.Image:
    """A field line squeezed to `height` px, like small print on a 300 dpi scan.

    Kept above the edge of legibility: below ~13 px the result depends on the Tesseract
    build and font, and the accuracy gain is measured in the OCR accuracy design doc.
    """
    line = render_line(text, 80)
    width = round(line.width * height / line.height * 0.7)
    small = line.resize((width, height), Image.Resampling.LANCZOS)
    return small.filter(ImageFilter.GaussianBlur(0.6))


@needs_tesseract
@pytest.mark.parametrize(("text", "height"), [("GEBZE VERGİ DAİRESİ", 14), ("İĞDE SOKAK 12", 14)])
def test_reads_small_condensed_region(text, height):
    assert TesseractEngine().read_region(_small_condensed(text, height)).text == text


def _boxed_between_neighbours(gap: int, cut: float) -> Image.Image:
    """A value line boxed on a dense page: the box clips the lines above and below it."""
    from PIL import ImageDraw, ImageFont

    from evrakci.pipeline.ocr.synthetic import find_font

    font = ImageFont.truetype(str(find_font()), 40)
    page = Image.new("L", (900, 300), 255)
    draw = ImageDraw.Draw(page)
    draw.text((20, 40), "Ticaret Sicil Müdürlüğü yazısı", fill=0, font=font)
    draw.text((20, 40 + gap), "GEBZE VERGİ DAİRESİ", fill=0, font=font)
    draw.text((20, 40 + 2 * gap), "Kayıt tarihi ve sayısı belgede", fill=0, font=font)
    top = 40 + gap - round(gap * cut)
    bottom = 40 + 2 * gap + round(gap * (1 - cut)) - 4
    return page.crop((10, top, 700, bottom)).filter(ImageFilter.GaussianBlur(0.5))


@needs_tesseract
@pytest.mark.parametrize(("gap", "cut"), [(44, 0.5), (46, 0.4), (48, 0.6)])
def test_region_read_drops_neighbour_lines_clipped_by_the_box(gap, cut):
    reading = TesseractEngine().read_region(_boxed_between_neighbours(gap, cut))
    assert reading.text == "GEBZE VERGİ DAİRESİ"
    assert reading.confidence >= 0.7  # not hidden as an uncertain value


def test_cut_fragments_go_only_when_a_whole_word_is_left():
    from evrakci.pipeline.ocr.engine import Word
    from evrakci.pipeline.ocr.tesseract import drop_cut_fragments

    size = (300, 100)
    inside = Word("GEBZE", (60, 40, 140, 60), 0.9)
    clipped = Word("yazı", (60, 0, 120, 12), 0.3)  # touches the top: a neighbour line
    sure_below = Word("12", (60, 85, 80, 100), 0.95)  # at the bottom but read with confidence
    tight_left = Word("No", (0, 40, 30, 60), 0.4)  # a tight box ends at the value: kept
    words = [clipped, inside, sure_below, tight_left]
    assert drop_cut_fragments(words, size) == [inside, sure_below, tight_left]
    assert drop_cut_fragments([clipped], size) == [clipped]  # nothing whole: keep what there is


def test_a_sure_piece_of_a_junk_edge_line_goes_with_its_line():
    from evrakci.pipeline.ocr.engine import Word
    from evrakci.pipeline.ocr.tesseract import drop_cut_fragments

    size = (400, 100)
    sliver = [Word("Lldg", (10, 0, 60, 14), 0.0), Word("Cu", (70, 0, 95, 16), 0.88),
              Word("yazı", (100, 0, 150, 14), 0.3)]  # the clipped line above: 0.39 on average
    value = [Word("GEBZE", (10, 40, 90, 60), 0.96), Word("VERGİ", (100, 40, 180, 60), 0.95)]
    assert drop_cut_fragments(sliver + value, size) == value


def test_a_sure_line_at_the_edge_stays():
    from evrakci.pipeline.ocr.engine import Word
    from evrakci.pipeline.ocr.tesseract import drop_cut_fragments

    size = (400, 100)
    first = [Word("ÖRNEK", (10, 0, 90, 18), 0.93), Word("GIDA", (100, 0, 160, 18), 0.6)]
    second = [Word("SANAYİ", (10, 40, 100, 60), 0.95)]  # a wrapped value in a tight box
    assert drop_cut_fragments(first + second, size) == [first[0], *second]  # the unsure word
    # still goes on its own, the sure line keeps its sure word


@needs_tesseract
def test_oversampled_pages_are_read_at_scan_resolution_with_page_boxes():
    from evrakci.pipeline.render import OVERSAMPLED

    sizes = []

    class Recording(TesseractEngine):
        def _run(self, image, psm):
            sizes.append(image.size)
            return super()._run(image, psm)

    line = render_line("Kayıt 2026", 40)
    big = line.resize((line.width * 3, line.height * 3), Image.Resampling.BICUBIC)
    plain = TesseractEngine().read_page(big)
    big.info[OVERSAMPLED] = 3.0
    engine = Recording()
    words = engine.read_page(big)
    assert set(sizes) == {line.size}  # read at the scan's own size (a short page twice)
    assert [w.text for w in words] == ["Kayıt", "2026"]
    for word, same in zip(words, plain, strict=True):  # boxes are on the rendered page
        assert all(abs(a - b) <= 9 for a, b in zip(word.box, same.box, strict=True))
    assert engine.read_region(big).text == "Kayıt 2026"
    assert sizes[-1][1] < big.height  # the box read too


def test_a_page_the_layout_pass_finds_almost_empty_is_read_as_sparse_text():
    from evrakci.pipeline.ocr.engine import Word

    calls = []

    class Faint(TesseractEngine):
        def _run(self, image, psm):
            calls.append(psm)
            if psm == 3:
                return [Word("Tescil", (0, 0, 10, 10), 0.4)]
            return [Word(t, (0, 0, 10, 10), 0.9) for t in ("Firma", "Unvanı:", "Sicil", "No:")]

    assert [w.text for w in Faint().read_page(Image.new("L", (100, 100), 255))] == [
        "Firma", "Unvanı:", "Sicil", "No:"]
    assert calls == [3, 11]

    class Full(TesseractEngine):
        def _run(self, image, psm):
            calls.append(psm)
            return [Word("söz", (0, 0, 10, 10), 0.9)] * 80

    calls.clear()
    Full().read_page(Image.new("L", (100, 100), 255))
    assert calls == [3]  # a page read well is read once


@needs_tesseract
def test_a_value_on_a_grey_printed_screen_is_read():
    import random

    line = render_line("ÖRNEK GIDA SANAYİ", 40)
    rng = random.Random(1)
    grey = Image.new("L", line.size)
    grey.putdata([rng.randint(196, 240) for _ in range(line.width * line.height)])
    on_grey = Image.composite(line, grey, line.point(lambda v: 255 if v < 128 else 0))
    assert TesseractEngine().read_region(on_grey).text == "ÖRNEK GIDA SANAYİ"


@needs_tesseract
def test_many_images_in_one_process_read_as_each_alone():
    from evrakci.pipeline.ocr.engine import EngineUnavailable

    images = [render_line("Örnek Sicil No: 4711"), Image.new("L", (300, 50), 255),
              render_line("Deneme Limited Şirketi"), Image.new("L", (5, 4), 0)]
    engine = TesseractEngine()
    alone = [engine.read_block(image) for image in images]
    assert alone[0] and alone[2]
    assert engine.read_blocks(images) == alone
    assert engine.read_blocks([]) == [] and engine.read_blocks(images[:1]) == alone[:1]

    read = engine._read

    def many_fail(data, psm):
        if data[:2] in (b"II", b"MM"):  # the TIFF of all images
            raise EngineUnavailable("Tesseract hata verdi")
        return read(data, psm)

    engine._read = many_fail  # then each is read on its own
    assert engine.read_blocks(images) == alone
