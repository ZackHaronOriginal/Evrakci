import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from evrakci.pipeline import inputs
from evrakci.pipeline.inputs import sorted_pdfs


def fake_stats(monkeypatch, fields):
    """Give each named file the stat fields in `fields` (name -> dict); others stat as usual."""
    real_stat = Path.stat

    def stat(self, *args, **kwargs):
        if self.name in fields:
            return SimpleNamespace(st_mode=0o100644, **fields[self.name])
        return real_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", stat)


def touch(folder, name, when=None):
    path = folder / name
    path.write_bytes(b"%PDF")
    if when is not None:
        os.utime(path, (when, when))
    return path


def names(paths):
    return [p.name for p in paths]


def test_by_modification_time(tmp_path):
    touch(tmp_path, "a.pdf", 300)
    touch(tmp_path, "b.pdf", 100)
    touch(tmp_path, "c.pdf", 200)
    assert names(sorted_pdfs(tmp_path, "degistirme")) == ["b.pdf", "c.pdf", "a.pdf"]


def test_creation_order_falls_back_to_mtime(tmp_path):
    touch(tmp_path, "a.pdf", 300)
    touch(tmp_path, "b.pdf", 100)
    result = names(sorted_pdfs(tmp_path))
    if hasattr(tmp_path.stat(), "st_birthtime"):
        assert sorted(result) == ["a.pdf", "b.pdf"]
    else:
        assert result == ["b.pdf", "a.pdf"]


def test_equal_times_use_natural_names(tmp_path):
    for name in ("tarama_10.pdf", "tarama_2.pdf", "Tarama_1.pdf"):
        touch(tmp_path, name, 500)
    assert names(sorted_pdfs(tmp_path, "degistirme")) == [
        "Tarama_1.pdf", "tarama_2.pdf", "tarama_10.pdf"]


def test_by_name_ignores_times(tmp_path):
    touch(tmp_path, "b.pdf", 100)
    touch(tmp_path, "a10.pdf", 300)
    touch(tmp_path, "a9.pdf", 200)
    assert names(sorted_pdfs(tmp_path, "ad")) == ["a9.pdf", "a10.pdf", "b.pdf"]


def test_only_pdfs_in_top_folder(tmp_path):
    touch(tmp_path, "a.PDF", 1)
    touch(tmp_path, "b.txt", 2)
    (tmp_path / "sub").mkdir()
    touch(tmp_path / "sub", "c.pdf", 3)
    (tmp_path / "d.pdf").mkdir()
    assert names(sorted_pdfs(tmp_path)) == ["a.PDF"]


def test_empty_folder_and_bad_order(tmp_path):
    assert sorted_pdfs(tmp_path) == []
    with pytest.raises(ValueError):
        sorted_pdfs(tmp_path, "rastgele")


def test_recursive_takes_subfolders_in_one_order(tmp_path):
    (tmp_path / "alt").mkdir()
    touch(tmp_path, "b.pdf", 300)
    touch(tmp_path / "alt", "a.PDF", 100)
    touch(tmp_path / "alt", "not.txt", 50)
    assert names(sorted_pdfs(tmp_path, "degistirme", recursive=True)) == ["a.PDF", "b.pdf"]
    assert names(sorted_pdfs(tmp_path, "degistirme")) == ["b.pdf"]  # the default stays flat
    assert names(sorted_pdfs(tmp_path, "ad", recursive=True)) == ["a.PDF", "b.pdf"]


# a.pdf: old modification, new change time; b.pdf: the reverse. The two orders disagree.
NO_BIRTHTIME = {"a.pdf": {"st_mtime": 100, "st_ctime": 300},
                "b.pdf": {"st_mtime": 300, "st_ctime": 100}}


def test_win32_without_birthtime_orders_by_ctime(tmp_path, monkeypatch):
    touch(tmp_path, "a.pdf")
    touch(tmp_path, "b.pdf")
    fake_stats(monkeypatch, NO_BIRTHTIME)
    monkeypatch.setattr(inputs, "sys", SimpleNamespace(platform="win32"))
    assert names(sorted_pdfs(tmp_path)) == ["b.pdf", "a.pdf"]


def test_linux_without_birthtime_orders_by_mtime(tmp_path, monkeypatch):
    touch(tmp_path, "a.pdf")
    touch(tmp_path, "b.pdf")
    fake_stats(monkeypatch, NO_BIRTHTIME)
    monkeypatch.setattr(inputs, "sys", SimpleNamespace(platform="linux"))
    assert names(sorted_pdfs(tmp_path)) == ["a.pdf", "b.pdf"]


def test_birthtime_wins_over_ctime_and_mtime(tmp_path, monkeypatch):
    touch(tmp_path, "a.pdf")
    touch(tmp_path, "b.pdf")
    fake_stats(monkeypatch, {
        "a.pdf": {"st_birthtime": 200, "st_mtime": 100, "st_ctime": 50},
        "b.pdf": {"st_birthtime": 100, "st_mtime": 300, "st_ctime": 400},
    })
    monkeypatch.setattr(inputs, "sys", SimpleNamespace(platform="win32"))
    assert names(sorted_pdfs(tmp_path)) == ["b.pdf", "a.pdf"]


def pdf_with_date(folder, name, when=None):
    from PIL import Image

    path = folder / name
    Image.new("L", (50, 50), 255).save(path, "PDF")
    data = path.read_bytes()  # Pillow writes the current time: replace it, same length
    start = data.find(b"/CreationDate")
    end = data.find(b")", start) + 1
    stamp = (b"" if when is None else
             f"/CreationDate (D:{when.strftime('%Y%m%d%H%M%S')}Z)".encode())
    assert len(stamp) <= end - start
    path.write_bytes(data[:start] + stamp.ljust(end - start) + data[end:])
    return path


def test_by_the_date_inside_the_pdf_without_one_last(tmp_path):
    from datetime import UTC, datetime

    pdf_with_date(tmp_path, "a.pdf", datetime(2026, 12, 3, 9, 0, tzinfo=UTC))
    pdf_with_date(tmp_path, "b.pdf", datetime(2026, 12, 1, 9, 0, tzinfo=UTC))
    pdf_with_date(tmp_path, "c.pdf")
    assert names(sorted_pdfs(tmp_path, "pdf")) == ["b.pdf", "a.pdf", "c.pdf"]
    assert inputs.pdf_creation_date(tmp_path / "b.pdf") == datetime(
        2026, 12, 1, 9, 0, tzinfo=UTC).timestamp()
    assert inputs.pdf_creation_date(tmp_path / "c.pdf") is None
    (tmp_path / "bozuk.pdf").write_bytes(b"degil")
    assert inputs.pdf_creation_date(tmp_path / "bozuk.pdf") is None


@pytest.mark.parametrize(("text", "expected"), [
    ("D:20261218093000+03'00'", "2026-12-18T06:30:00+00:00"),
    ("D:20261218093000Z", "2026-12-18T09:30:00+00:00"),
    ("D:20261218", "2026-12-18T00:00:00+00:00"),
    ("D:20261218093000-05'30'", "2026-12-18T15:00:00+00:00"),
])
def test_pdf_date_text_is_read_with_its_zone(monkeypatch, tmp_path, text, expected):
    from datetime import UTC, datetime

    class Doc:
        def __init__(self, _path):
            pass

        def get_metadata_dict(self):
            return {"CreationDate": text}

        def close(self):
            pass

    import pypdfium2

    monkeypatch.setattr(pypdfium2, "PdfDocument", Doc)
    got = inputs.pdf_creation_date(tmp_path / "x.pdf")
    assert datetime.fromtimestamp(got, UTC).isoformat() == expected


def test_by_size(tmp_path):
    for name, size in (("a.pdf", 30), ("b.pdf", 10), ("c.pdf", 20)):
        (tmp_path / name).write_bytes(b"%" * size)
    assert names(sorted_pdfs(tmp_path, "boyut")) == ["b.pdf", "c.pdf", "a.pdf"]


def test_the_tie_break_is_a_setting(tmp_path):
    touch(tmp_path, "c.pdf", 1000)
    touch(tmp_path, "a.pdf", 1000)
    touch(tmp_path, "b.pdf", 1000)
    (tmp_path / "c.pdf").write_bytes(b"%PDF" + b"x" * 5)  # the biggest
    os.utime(tmp_path / "c.pdf", (1000, 1000))
    (tmp_path / "a.pdf").write_bytes(b"%PDF" + b"x" * 9)
    os.utime(tmp_path / "a.pdf", (1000, 1000))
    assert names(sorted_pdfs(tmp_path, "degistirme")) == ["a.pdf", "b.pdf", "c.pdf"]
    assert names(sorted_pdfs(tmp_path, "degistirme", tie="boyut")) == ["b.pdf", "c.pdf",
                                                                       "a.pdf"]
    with pytest.raises(ValueError):
        sorted_pdfs(tmp_path, "degistirme", tie="renk")


def test_a_pdf_date_at_the_calendars_edge_is_no_date(monkeypatch, tmp_path):
    import pypdfium2

    class Doc:
        def __init__(self, _path):
            pass

        def get_metadata_dict(self):
            return {"CreationDate": "D:00010101000000+01'00'"}

        def close(self):
            pass

    monkeypatch.setattr(pypdfium2, "PdfDocument", Doc)
    assert inputs.pdf_creation_date(tmp_path / "x.pdf") is None
