import json

from fakes import make_pdf
from PIL import Image

from evrakci.cli import main
from evrakci.pipeline.ocr.engine import Reading, Word


def runner(tmp_path, group="sablon"):
    root = str(tmp_path / "sablonlar")

    def run(*args, group=group):
        argv = ["--sablon-kok", root, *([group] if group else []), *args]
        return main(argv)

    return run


def liste(tmp_path):
    root = str(tmp_path / "sablonlar")
    return lambda *args: main(["--sablon-kok", root, "etiket-listesi", *args])


def make(run, capsys):
    assert run("olustur", "Belge") == 0
    tid = capsys.readouterr().out.strip().splitlines()[-1]
    run("degisken-ekle", tid, "Ünvan")
    run("degisken-ekle", tid, "Sicil No")
    run("bolum-ekle", tid, "Ünvan", "--sayfa", "1", "--kutu", "10,10,200,100")
    capsys.readouterr()
    return tid


def shown(run, capsys, tid):
    assert run("goster", tid, "--json") == 0
    return json.loads(capsys.readouterr().out)


def test_label_section_happy_path_and_back_to_box(tmp_path, capsys):
    run = runner(tmp_path)
    tid = make(run, capsys)
    assert run("etiket", tid, "Ünvan", "1", "--etiket", "Şube ünvanı", "--etiket", "Ünvanı",
               "--hassas") == 0
    assert "etiket bölümü oldu" in capsys.readouterr().out
    section = shown(run, capsys, tid)["variables"][0]["sections"][0]
    assert section["anchor"]["labels"] == ["Şube ünvanı", "Ünvanı"]
    # Sağında is the default: to the search area's right edge (a 22 mm label is assumed)
    assert section["anchor"]["range_mm"] == [1.0, -1.0, 168.0, 5.0]
    assert section["box_mm"] == [10, 10, 200, 100] and section["sensitive"] is True
    assert run("goster", tid) == 0
    out = capsys.readouterr().out
    assert 'arama alanı 10, 10, 200, 100 mm' in out
    assert 'etiket: "Şube ünvanı", "Ünvanı"' in out and "hassas alan" in out
    assert run("etiket", tid, "Ünvan", "1", "--alt") == 0  # keeps the labels, new range
    capsys.readouterr()
    anchor = shown(run, capsys, tid)["variables"][0]["sections"][0]["anchor"]
    assert anchor["labels"] == ["Şube ünvanı", "Ünvanı"] and anchor["range_mm"][1] == 4.0
    assert run("etiket", tid, "Ünvan", "1", "--aralik", "0", "-2", "60", "8", "--bosluk", "5") == 0
    capsys.readouterr()
    anchor = shown(run, capsys, tid)["variables"][0]["sections"][0]["anchor"]
    assert anchor["range_mm"] == [0, -2, 60, 8] and anchor["gap_mm"] == 5
    assert run("etiket", tid, "Ünvan", "1", "--kaldir") == 0
    capsys.readouterr()
    section = shown(run, capsys, tid)["variables"][0]["sections"][0]
    assert "anchor" not in section and not section.get("sensitive")


def test_label_refusals(tmp_path, capsys):
    run = runner(tmp_path)
    tid = make(run, capsys)
    assert run("etiket", tid, "Ünvan", "5", "--etiket", "X") == 2  # unknown section
    assert "Bölüm yok" in capsys.readouterr().err
    assert run("etiket", tid, "Ünvan", "1", "--etiket", "X", "--serit", "--alt") == 2
    assert "etiketin altında olmamalı" in capsys.readouterr().err  # strip wholly below
    assert run("etiket", tid, "Ünvan", "1", "--etiket", "X", "--serit", "--aralik",
               "-5", "3", "40", "9") == 2
    capsys.readouterr()
    assert run("etiket", tid, "Ünvan", "1") == 2  # nothing to look for
    assert "en az bir --etiket" in capsys.readouterr().err
    assert run("etiket", tid, "Ünvan", "1", "--ortak", "Yok") == 2
    assert "Ortak etiket listesi yok: Yok" in capsys.readouterr().err
    assert run("etiket", tid, "Ünvan", "1", "--etiket", "X", "--sag", "--alt") == 2
    capsys.readouterr()
    assert shown(run, capsys, tid)["variables"][0]["sections"][0].get("anchor") is None


def test_strip_label_with_shared_list(tmp_path, capsys):
    run, lists = runner(tmp_path), liste(tmp_path)
    tid = make(run, capsys)
    assert lists("olustur", "Ünvanlar", "--tur", "Ünvan") == 0
    assert lists("ekle", "Ünvanlar", "Şube ünvanı") == 0
    assert run("etiket", tid, "Ünvan", "1", "--ortak", "Ünvanlar", "--serit") == 0
    capsys.readouterr()
    anchor = shown(run, capsys, tid)["variables"][0]["sections"][0]["anchor"]
    assert anchor["shared"] == "Ünvanlar" and anchor["strip"] is True
    assert run("goster", tid) == 0
    assert "ortak liste: Ünvanlar" in capsys.readouterr().out


def test_shapes_suffixes_roles(tmp_path, capsys):
    run = runner(tmp_path)
    tid = make(run, capsys)
    assert run("bicim", tid, "Sicil No", "ekle", "####") == 0
    assert run("bicim", tid, "Sicil No", "ekle", "@+/#+") == 0
    assert run("bicim", tid, "Sicil No", "ekle", "+#") == 2  # a + must follow # or @
    capsys.readouterr()
    assert run("bicim", tid, "Sicil No", "listele") == 0
    assert capsys.readouterr().out.splitlines() == ["1. ####", "2. @+/#+"]
    assert run("bicim", tid, "Sicil No", "kaldir", "1") == 0
    assert run("bicim", tid, "Sicil No", "kaldir", "7") == 2
    assert "Biçim yok" in capsys.readouterr().err

    assert run("ek", tid, "ekle", "ŞUBESİ") == 0
    assert run("ek", tid, "ekle", "MERKEZİ") == 0
    assert run("ek", tid, "ekle", "şubesi") == 2  # a duplicate, Turkish case ignored
    assert run("ek", tid, "Ünvan", "acik") == 0
    capsys.readouterr()
    assert run("ek", tid, "listele") == 0
    assert capsys.readouterr().out.splitlines() == ["1. ŞUBESİ", "2. MERKEZİ"]
    assert run("ek", tid, "kaldir", "2") == 0
    assert run("ek", tid, "Yok", "acik") == 2
    assert "Değişken yok: Yok" in capsys.readouterr().err
    assert run("ek", tid, "Ünvan", "belki") == 2
    capsys.readouterr()

    assert run("firma-adi", tid, "Ünvan", "acik") == 0
    assert run("anahtar", tid, "Ünvan", "acik") == 2  # one role only
    capsys.readouterr()
    assert run("anahtar", tid, "Sicil No", "acik") == 0
    assert run("firma-adi", tid, "Sicil No", "acik") == 2
    assert "hem gruplama anahtarı hem firma adı" in capsys.readouterr().err

    assert run("goster", tid) == 0
    out = capsys.readouterr().out
    assert "Kaldırılacak ekler: ŞUBESİ" in out
    assert "    firma adı, ekler kaldırılır" in out
    assert "    gruplama anahtarı" in out and "biçimler: @+/#+" in out
    data = shown(run, capsys, tid)
    assert data["strip_suffixes"] == ["ŞUBESİ"]


def test_label_list_commands(tmp_path, capsys):
    run, lists = runner(tmp_path), liste(tmp_path)
    assert lists("listele") == 0
    assert "Ortak etiket listeleri: (yok)" in capsys.readouterr().out
    assert lists("olustur", "Ünvanlar", "--tur", "Ünvan") == 0
    assert lists("olustur", "ünvanlar") == 2  # same name
    assert lists("ekle", "Ünvanlar", "Şube ünvanı") == 0
    assert lists("ekle", "Ünvanlar", "Ünvanı") == 0
    assert lists("ekle", "Yok", "X") == 2
    capsys.readouterr()
    assert lists("listele", "Ünvanlar") == 0
    assert capsys.readouterr().out.splitlines() == [
        "Ünvanlar (Ünvan)  2 etiket", "  1. Şube ünvanı", "  2. Ünvanı"]
    assert lists("kaldir", "Ünvanlar", "1") == 0
    assert lists("kaldir", "Ünvanlar", "9") == 2
    capsys.readouterr()

    tid = make(run, capsys)
    assert run("etiket", tid, "Ünvan", "1", "--ortak", "Ünvanlar") == 0
    capsys.readouterr()
    assert lists("sil", "Ünvanlar") == 2  # used by a template
    err = capsys.readouterr().err
    assert "önce şablonlardan ayırın: Belge" in err
    assert run("etiket", tid, "Ünvan", "1", "--kaldir") == 0
    assert lists("sil", "Ünvanlar") == 0
    assert lists("sil", "Ünvanlar") == 2
    capsys.readouterr()
    assert lists("listele") == 0
    assert "(yok)" in capsys.readouterr().out


def test_import_merge_or_skip_and_missing_list(tmp_path, capsys):
    src_lists = runner(tmp_path / "a", "etiket-listesi")
    src = runner(tmp_path / "a")
    src_lists("olustur", "L", "--tur", "Ünvan")
    src_lists("ekle", "L", "Ünvan")
    src_lists("ekle", "L", "Firma")
    src("olustur", "Belge")
    tid = capsys.readouterr().out.strip().splitlines()[-1]
    src("degisken-ekle", tid, "Ünvan")
    src("bolum-ekle", tid, "Ünvan", "--sayfa", "1", "--kutu", "10,10,200,100")
    assert src("etiket", tid, "Ünvan", "1", "--ortak", "L") == 0
    out = tmp_path / "dis.json"
    assert src("disa-aktar", tid, str(out)) == 0
    capsys.readouterr()

    dst_lists = runner(tmp_path / "b", "etiket-listesi")
    dst = runner(tmp_path / "b")
    dst_lists("olustur", "L")
    dst_lists("ekle", "L", "Sahibi")
    assert dst("ice-aktar", str(out)) == 2  # differs: a choice is needed
    assert "--birlestir" in capsys.readouterr().err
    assert dst("ice-aktar", str(out), "--atla") == 0
    capsys.readouterr()
    dst_lists("listele", "L")
    assert capsys.readouterr().out.splitlines() == ["L  1 etiket", "  1. Sahibi"]
    assert dst("ice-aktar", str(out), "--birlestir") == 0
    capsys.readouterr()
    dst_lists("listele", "L")
    assert capsys.readouterr().out.splitlines()[0] == "L  3 etiket"

    data = json.loads(out.read_text(encoding="utf-8"))
    del data["etiket_listeleri"]
    out.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    empty = runner(tmp_path / "c")
    assert empty("ice-aktar", str(out)) == 2
    assert "ortak liste" in capsys.readouterr().err
    assert empty("listele") == 0
    assert capsys.readouterr().out == ""  # nothing written


class FakeEngine:
    name = "fake"

    def available(self):
        return None

    def read_page(self, image):
        return [Word("Ünvanı", (300, 300, 500, 360), 0.9)]

    def read_region(self, image):
        return Reading("ÖRNEK LTD", 0.95)


def test_test_command_reports_where_the_label_was_found(tmp_path, capsys, monkeypatch):
    from evrakci.cli import templates as cli_templates

    monkeypatch.setattr(cli_templates, "default_engine", FakeEngine)
    run = runner(tmp_path)
    tid = make(run, capsys)
    run("etiket", tid, "Ünvan", "1", "--etiket", "Ünvanı")
    run("degisken-ekle", tid, "Adres")
    run("bolum-ekle", tid, "Adres", "--sayfa", "1", "--kutu", "10,10,200,100")
    run("etiket", tid, "Adres", "1", "--etiket", "Adresi")
    pdf = make_pdf(tmp_path / "ornek.pdf", [Image.new("L", (2480, 3508), 255)], dpi=300)
    capsys.readouterr()
    assert run("test", tid, str(pdf)) == 0
    out = capsys.readouterr().out
    assert 'Etiket: Ünvan, 1. bölüm: sayfa 1, "Ünvanı" bulundu; okunan alan' in out
    assert "mm" in out and 'Ünvan: "ÖRNEK LTD"' in out
    assert "Etiket: Adres, 1. bölüm: Etiket bulunamadı: Adresi" in out


def test_compare_only_the_first_characters(tmp_path, capsys):
    run = runner(tmp_path)
    tid = make(run, capsys)
    assert run("karsilastir", tid, "Sicil No", "11") == 0
    assert "ilk 11" in capsys.readouterr().out
    assert shown(run, capsys, tid)["variables"][1]["compare_chars"] == 11
    assert run("goster", tid) == 0
    assert "ilk 11 karakter karşılaştırılır" in capsys.readouterr().out
    assert run("karsilastir", tid, "Sicil No", "1000") == 2
    assert "0 ile 999" in capsys.readouterr().err
    assert run("karsilastir", tid, "Sicil No", "0") == 0
    assert "tümü" in capsys.readouterr().out
