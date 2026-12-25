import json
import os

import pytest
from fakes import make_pdf, text_page

from evrakci.cli import jobs, main
from evrakci.pipeline.ocr.engine import EngineUnavailable, Reading
from evrakci.pipeline.render import OpenPages


def setup(tmp_path, capsys):
    roots = ["--kok", str(tmp_path / "isler"), "--sablon-kok", str(tmp_path / "sablonlar")]

    def run(*args):
        return main([*roots, *args])

    def last_line():
        return capsys.readouterr().out.strip().splitlines()[-1]

    assert run("sablon", "olustur", "Grup") == 0
    tid = last_line()
    run("sablon", "degisken-ekle", tid, "VKN", "--zorunlu")
    run("sablon", "bolum-ekle", tid, "VKN", "--sayfa", "1", "--kutu", "15,25,170,37")
    run("sablon", "anahtar", tid, "VKN", "acik")
    capsys.readouterr()
    return run, last_line, tid


class FakeEngine:
    """Reads the given texts, one per region read, in order."""

    def __init__(self, texts):
        self.texts = list(texts)

    def available(self):
        return None

    def read_region(self, image):
        return Reading(self.texts.pop(0), 0.95)


def folder_job(tmp_path, run, last_line, count=3):
    scans = tmp_path / "taramalar"
    scans.mkdir()
    for number in range(count):
        make_pdf(scans / f"tarama_{number + 1}.pdf", [text_page(str(number))])
        os.utime(scans / f"tarama_{number + 1}.pdf", (1000 + number, 1000 + number))
    assert run("is", "olustur", "İş", "--klasor", str(scans), "--sirala", "degistirme") == 0
    return last_line()


def test_olustur_klasor_makes_batches_in_order(tmp_path, capsys):
    run, last_line, _ = setup(tmp_path, capsys)
    job = folder_job(tmp_path, run, last_line)
    run("is", "goster", job, "--json")
    batches = json.loads(capsys.readouterr().out)["job"]["batches"]
    assert [b["file_name"] for b in batches] == [f"tarama_{n}.pdf" for n in (1, 2, 3)]


def test_klasor_and_pdf_together_refused(tmp_path, capsys):
    run, _, _ = setup(tmp_path, capsys)
    one = make_pdf(tmp_path / "a.pdf", [text_page()])
    assert run("is", "olustur", "İş", str(one), "--klasor", str(tmp_path)) == 2
    assert "Ya PDF dosyaları ya da --klasor verin, ikisi birden değil." in capsys.readouterr().err
    assert run("is", "olustur", "İş") == 2
    empty = tmp_path / "bos"
    empty.mkdir()
    assert run("is", "olustur", "İş", "--klasor", str(empty)) == 2
    assert "Klasörde PDF yok" in capsys.readouterr().err


def test_ekle_klasor_saves_once_and_skips_broken(tmp_path, capsys, monkeypatch):
    run, last_line, _ = setup(tmp_path, capsys)
    first = make_pdf(tmp_path / "ilk.pdf", [text_page()])
    run("is", "olustur", "İş", str(first))
    job = last_line()
    more = tmp_path / "devam"
    more.mkdir()
    for number in (1, 2):
        make_pdf(more / f"s{number}.pdf", [text_page()])
    (more / "bozuk.pdf").write_bytes(b"degil")
    saves = []
    real = jobs.JobStore.save
    monkeypatch.setattr(jobs.JobStore, "save", lambda self, j: (saves.append(1), real(self, j))[1])
    assert run("is", "ekle", job, "--klasor", str(more), "--sirala", "ad") == 0
    captured = capsys.readouterr()
    assert len(saves) == 1
    assert "bozuk.pdf" in captured.err and "b2 eklendi" in captured.out
    assert "b3 eklendi" in captured.out
    run("is", "goster", job, "--json")
    names = [b["file_name"] for b in json.loads(capsys.readouterr().out)["job"]["batches"]]
    assert names == ["ilk.pdf", "s1.pdf", "s2.pdf"]


def make_plan_file(tmp_path, run, last_line, monkeypatch, tid):
    job = folder_job(tmp_path, run, last_line)
    monkeypatch.setattr(jobs, "default_engine", lambda: FakeEngine(["AAAA", "AAAA", "BBBB"]))
    plan = tmp_path / "plan.json"
    assert run("is", "plan-olustur", job, "--sablon", tid, "--cikti", str(plan)) == 0
    return job, plan


def test_plan_olustur_and_uygula(tmp_path, capsys, monkeypatch):
    run, last_line, tid = setup(tmp_path, capsys)
    job, plan = make_plan_file(tmp_path, run, last_line, monkeypatch, tid)
    out = capsys.readouterr().out
    assert "2 belge, 0 belirsiz kesim" in out and str(plan) in out
    data = json.loads(plan.read_text(encoding="utf-8"))
    assert [g["pages"] for g in data["groups"]] == [["b1/0", "b2/0"], ["b3/0"]]
    assert run("is", "plan-uygula", job, str(plan)) == 0
    assert "2 belge" in capsys.readouterr().out
    run("is", "goster", job, "--json")
    documents = json.loads(capsys.readouterr().out)["documents"]
    assert [d["positions"] for d in documents] == [[1, 2], [3]]


def test_plan_olustur_page_range(tmp_path, capsys, monkeypatch):
    run, last_line, tid = setup(tmp_path, capsys)
    job = folder_job(tmp_path, run, last_line)
    monkeypatch.setattr(jobs, "default_engine", lambda: FakeEngine(["AAAA", "BBBB"]))
    plan = tmp_path / "plan.json"
    assert run("is", "plan-olustur", job, "--sablon", tid, "--sayfalar", "2-3",
               "--cikti", str(plan)) == 0
    pages = json.loads(plan.read_text(encoding="utf-8"))["pages"]
    assert [p["position"] for p in pages] == [2, 3]


def test_stale_plan_exits_2(tmp_path, capsys, monkeypatch):
    run, last_line, tid = setup(tmp_path, capsys)
    job, plan = make_plan_file(tmp_path, run, last_line, monkeypatch, tid)
    run("is", "kes", job, "2")
    capsys.readouterr()
    assert run("is", "plan-uygula", job, str(plan)) == 2
    assert "değişti" in capsys.readouterr().err


def test_plan_uygula_missing_template(tmp_path, capsys, monkeypatch):
    run, last_line, tid = setup(tmp_path, capsys)
    job, plan = make_plan_file(tmp_path, run, last_line, monkeypatch, tid)
    run("sablon", "sil", tid)
    capsys.readouterr()
    assert run("is", "plan-uygula", job, str(plan)) == 2
    assert f"Şablon bulunamadı: {tid}" in capsys.readouterr().err


def test_plan_olustur_engine_unavailable(tmp_path, capsys, monkeypatch):
    run, last_line, tid = setup(tmp_path, capsys)
    job = folder_job(tmp_path, run, last_line)

    class Down(FakeEngine):
        def available(self):
            return "Tesseract kurulu değil"

    monkeypatch.setattr(jobs, "default_engine", lambda: Down([]))
    assert run("is", "plan-olustur", job, "--sablon", tid,
               "--cikti", str(tmp_path / "p.json")) == 2
    assert "Tesseract kurulu değil" in capsys.readouterr().err


def test_plan_olustur_interrupt_saves_and_exits_130(tmp_path, capsys, monkeypatch):
    run, last_line, tid = setup(tmp_path, capsys)
    job = folder_job(tmp_path, run, last_line)

    class Stops(FakeEngine):
        def read_region(self, image):
            if not self.texts:
                raise KeyboardInterrupt
            return super().read_region(image)

    monkeypatch.setattr(jobs, "default_engine", lambda: Stops(["AAAA"]))
    plan = tmp_path / "p.json"
    assert run("is", "plan-olustur", job, "--sablon", tid, "--cikti", str(plan)) == 130
    assert "sürdürebilirsiniz" in capsys.readouterr().err and not plan.exists()


def test_plan_olustur_goes_on_from_a_run_that_was_killed(tmp_path, capsys, monkeypatch):
    run, last_line, tid = setup(tmp_path, capsys)
    job = folder_job(tmp_path, run, last_line)
    plan = tmp_path / "p.json"

    class Killed(BaseException):
        pass

    class Dies(FakeEngine):
        def read_region(self, image):
            if not self.texts:
                raise Killed
            return super().read_region(image)

    monkeypatch.setattr(jobs, "default_engine", lambda: Dies(["AAAA"]))
    with monkeypatch.context() as patch, pytest.raises(Killed):
        patch.setattr(jobs.JobStore, "save", lambda self, job: None)  # no time to save
        run("is", "plan-olustur", job, "--sablon", tid, "--cikti", str(plan), "--hizli")
    journal = list(tmp_path.rglob("okuma.jsonl"))
    assert len(journal) == 1 and not plan.exists()
    engine = FakeEngine(["BBBB", "BBBB"])  # only the pages left
    monkeypatch.setattr(jobs, "default_engine", lambda: engine)
    assert run("is", "plan-olustur", job, "--sablon", tid, "--cikti", str(plan), "--hizli") == 0
    assert json.loads(plan.read_text(encoding="utf-8"))["groups"]
    assert not journal[0].exists()


def test_sec_kesim(tmp_path, capsys, monkeypatch):
    run, last_line, tid = setup(tmp_path, capsys)
    job = folder_job(tmp_path, run, last_line)
    monkeypatch.setattr(jobs, "default_engine", lambda: FakeEngine(["AAAA", "AAAB", "BBBB"]))
    plan = tmp_path / "plan.json"
    run("is", "plan-olustur", job, "--sablon", tid, "--cikti", str(plan))
    run("is", "plan-uygula", job, str(plan))
    capsys.readouterr()
    assert run("is", "sec", job, "kesim") == 0
    out = capsys.readouterr().out
    assert "sayfa seçildi" in out and "Eşleşen" not in out
    assert run("is", "sec", job, "kesim", "--neden", "okunamadi") == 0
    assert "Eşleşen sayfa yok." in capsys.readouterr().out
    assert run("is", "sec", job, "kesim", "--neden", "yok") == 2


def test_plan_olustur_a_bad_page_does_not_stop_the_run(tmp_path, capsys, monkeypatch):
    run, last_line, tid = setup(tmp_path, capsys)
    job = folder_job(tmp_path, run, last_line)

    class Flaky(FakeEngine):
        def read_region(self, image):
            text = self.texts.pop(0)
            if text == "HATA":
                raise EngineUnavailable("Tesseract hata verdi")
            return Reading(text, 0.95)

    monkeypatch.setattr(jobs, "default_engine", lambda: Flaky(["AAAA", "HATA", "AAAA"]))
    plan = tmp_path / "plan.json"
    assert run("is", "plan-olustur", job, "--sablon", tid, "--cikti", str(plan)) == 0
    out = capsys.readouterr().out
    assert "1 sayfa okunamadı: sayfa 2" in out and "Tesseract hata verdi" in out
    assert plan.exists()
    monkeypatch.setattr(jobs, "default_engine", lambda: Flaky(["AAAA"]))  # only page 2 again
    assert run("is", "plan-olustur", job, "--sablon", tid, "--cikti", str(plan)) == 0
    assert "okunamadı" not in capsys.readouterr().out


class Untouchable(FakeEngine):
    """Fails the test if anything is read (or even probed)."""

    def available(self):
        raise AssertionError("checked before the engine")


def test_plan_olustur_refuses_a_template_without_a_grouping_key(tmp_path, capsys, monkeypatch):
    run, last_line, tid = setup(tmp_path, capsys)
    job = folder_job(tmp_path, run, last_line)
    run("sablon", "anahtar", tid, "VKN", "kapali")
    capsys.readouterr()
    monkeypatch.setattr(jobs, "default_engine", lambda: Untouchable([]))
    assert run("is", "plan-olustur", job, "--sablon", tid, "--cikti",
               str(tmp_path / "p.json")) == 2
    assert "gruplama anahtarı işaretli değil" in capsys.readouterr().err


def test_plan_olustur_refuses_a_filtered_range(tmp_path, capsys, monkeypatch):
    run, last_line, tid = setup(tmp_path, capsys)
    job = folder_job(tmp_path, run, last_line)
    run("is", "filtre", job, "3-3", "1")
    capsys.readouterr()
    monkeypatch.setattr(jobs, "default_engine", lambda: Untouchable([]))
    assert run("is", "plan-olustur", job, "--sablon", tid, "--cikti",
               str(tmp_path / "p.json")) == 2
    assert "'her N sayfa' filtresi var" in capsys.readouterr().err
    monkeypatch.setattr(jobs, "default_engine", lambda: FakeEngine(["AAAA", "AAAA"]))
    assert run("is", "plan-olustur", job, "--sablon", tid, "--sayfalar", "1-2", "--cikti",
               str(tmp_path / "p.json")) == 0


def test_plan_olustur_refuses_a_missing_output_folder(tmp_path, capsys, monkeypatch):
    run, last_line, tid = setup(tmp_path, capsys)
    job = folder_job(tmp_path, run, last_line)
    monkeypatch.setattr(jobs, "default_engine", lambda: Untouchable([]))
    assert run("is", "plan-olustur", job, "--sablon", tid, "--cikti",
               str(tmp_path / "yok" / "p.json")) == 2
    assert "klasörü yok" in capsys.readouterr().err


def test_plan_olustur_hizli_reads_fewer_pages_for_the_same_plan(tmp_path, capsys, monkeypatch):
    run, last_line, tid = setup(tmp_path, capsys)
    scans = tmp_path / "taramalar"
    scans.mkdir()
    make_pdf(scans / "tarama.pdf", [text_page(str(n)) for n in range(12)])
    assert run("is", "olustur", "İş", "--klasor", str(scans)) == 0
    job = last_line()
    texts = ["1111111111"] * 7 + ["2222222222"] * 5

    class ByPage(FakeEngine):
        reads = 0

        def read_region(self, image):
            ByPage.reads += 1
            return Reading(texts[self.order.pop(0)], 0.95)

    engine = ByPage([])
    engine.order = []
    real = OpenPages.render

    def render(self, path, index, rotation=0):
        engine.order.append(index)
        return real(self, path, index, rotation)

    monkeypatch.setattr(OpenPages, "render", render)
    monkeypatch.setattr(jobs, "default_engine", lambda: engine)
    plan = tmp_path / "plan.json"
    assert run("is", "plan-olustur", job, "--sablon", tid, "--cikti", str(plan), "--hizli",
               "--atlama", "3") == 0
    out = capsys.readouterr().out
    written = json.loads(plan.read_text(encoding="utf-8"))
    assert [len(g["pages"]) for g in written["groups"]] == [7, 5]
    used = 12 - sum(1 for p in written["pages"] if p.get("skipped"))
    assert used < 12 and f"Hızlı bölme: {used} / 12 sayfa okundu" in out
    assert used <= ByPage.reads  # free workers may read pages the search never asks for
    assert run("is", "plan-uygula", job, str(plan)) == 0


def test_plan_olustur_refuses_a_negative_span(tmp_path, capsys):
    run, last_line, tid = setup(tmp_path, capsys)
    job = folder_job(tmp_path, run, last_line)
    assert run("is", "plan-olustur", job, "--sablon", tid, "--cikti",
               str(tmp_path / "p.json"), "--hizli", "--atlama", "-1") == 2


def test_olustur_klasor_esitlik_breaks_equal_times(tmp_path, capsys):
    run, last_line, _ = setup(tmp_path, capsys)
    scans = tmp_path / "taramalar"
    scans.mkdir()
    for name, pages in (("a.pdf", 3), ("b.pdf", 1), ("c.pdf", 2)):
        make_pdf(scans / name, [text_page(str(n)) for n in range(pages)])
        os.utime(scans / name, (1000, 1000))  # scanned in the same second
    assert run("is", "olustur", "İş", "--klasor", str(scans), "--sirala", "degistirme",
               "--esitlik", "boyut") == 0
    job = last_line()
    run("is", "goster", job, "--json")
    batches = json.loads(capsys.readouterr().out)["job"]["batches"]
    assert [b["file_name"] for b in batches] == ["b.pdf", "c.pdf", "a.pdf"]
