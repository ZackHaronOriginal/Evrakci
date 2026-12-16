import os

import pytest

from evrakci.pipeline.inputs import sorted_pdfs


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
