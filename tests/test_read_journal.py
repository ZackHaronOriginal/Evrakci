"""A "Değere göre böl" read that is killed goes on from its journal, with the same result."""

import json

import pytest
from test_fast_grouping import FieldEngine, batch, groups, mixed_template

from evrakci.pipeline.fastsplit import SplitOptions
from evrakci.pipeline.journal import ReadJournal
from evrakci.pipeline.ocr.engine import Word
from evrakci.pipeline.runs import read_runs
from evrakci.pipeline.templates.model import Anchor, Section, template_revision

PAGES = ([{"Sicil": "1111111111", "Ünvan": "ALFA GIDA LTD. ŞTİ."}] * 6 + [{}] * 2
         + [{"Sicil": "2222222222"}] * 5 + [{"Ünvan": "BETA YAPI A.Ş."}] * 7)


class Killed(BaseException):
    """The program dies: nothing after it runs."""


class DyingEngine(FieldEngine):
    def __init__(self, pages, after=None):
        super().__init__(pages)
        self.after = after

    def read_region(self, image):
        if self.after is not None and self.reads >= self.after:
            raise Killed
        return super().read_region(image)


def journal_of(tmp_path, rotations=None):
    file = tmp_path / "a.pdf"
    if not file.exists():
        file.write_bytes(b"pdf")
    return ReadJournal(tmp_path / "okuma.jsonl", {"a": file}, rotations or {})


@pytest.mark.parametrize("options", [SplitOptions(fast=False, workers=3), SplitOptions(workers=3),
                                     SplitOptions(bisect=False, workers=3)])
def test_a_killed_read_goes_on_and_ends_as_if_never_killed(tmp_path, options):
    t = mixed_template()
    job, ids, page_image = batch(PAGES)
    whole = FieldEngine(PAGES)
    expected = read_runs(job, t, ids, page_image, whole, options)

    lost, _, _ = batch(PAGES)
    with pytest.raises(Killed):
        read_runs(lost, t, ids, page_image, DyingEngine(PAGES, whole.reads // 2), options,
                  journal=journal_of(tmp_path))
    kept = len((tmp_path / "okuma.jsonl").read_text(encoding="utf-8").split())
    assert kept

    again, _, _ = batch(PAGES)  # the job as the file has it: without any reading
    rest = FieldEngine(PAGES)
    result = read_runs(again, t, ids, page_image, rest, options, journal=journal_of(tmp_path))
    assert rest.reads < whole.reads
    assert again.page_values == job.page_values
    assert groups(again, t, ids, result.skipped) == groups(job, t, ids, expected.skipped)


def one_page(tmp_path):
    """A job with one page in the journal: (job, template source, page id, its values)."""
    t = mixed_template()
    job, ids, page_image = batch(PAGES[:1])
    read_runs(job, t, ids, page_image, FieldEngine(PAGES[:1]), SplitOptions(fast=False),
              journal=journal_of(tmp_path))
    return batch(PAGES[:1])[0], (t.id, template_revision(t)), ids[0], job.page_values[ids[0]]


def test_the_journal_gives_back_what_was_read(tmp_path):
    job, source, pid, values = one_page(tmp_path)
    journal_of(tmp_path).restore(job, source, [pid])
    assert job.page_values == {pid: values} and job.page_value_sources == {pid: source}


def test_a_page_that_changed_since_is_read_again(tmp_path):
    job, source, pid, _ = one_page(tmp_path)
    journal_of(tmp_path, {pid: 90}).restore(job, source, [pid])  # turned
    journal_of(tmp_path).restore(job, (source[0], "başka"), [pid])  # another template revision
    journal_of(tmp_path).restore(job, source, [])  # not in the range
    (tmp_path / "a.pdf").write_bytes(b"another file")
    journal_of(tmp_path).restore(job, source, [pid])
    assert not job.page_values and not job.page_value_sources


def test_a_line_cut_off_by_the_kill_spoils_only_itself(tmp_path):
    job, source, pid, values = one_page(tmp_path)
    file = tmp_path / "okuma.jsonl"
    line = file.read_text(encoding="utf-8")
    file.write_text(line[: len(line) // 2] + line, encoding="utf-8")
    journal_of(tmp_path).restore(job, source, [pid])
    assert job.page_values == {pid: values}
    assert json.loads(line)["page"][0] == pid


def test_a_journal_that_cannot_be_written_does_not_stop_the_read(tmp_path):
    t = mixed_template()
    job, ids, page_image = batch(PAGES)
    journal = ReadJournal(tmp_path / "yok" / "okuma.jsonl", {}, {})
    result = read_runs(job, t, ids, page_image, FieldEngine(PAGES), SplitOptions(fast=False),
                       journal=journal)
    assert result.read == len(PAGES)
    journal.clear()


def test_a_name_learnt_after_the_kill_is_found_on_a_page_read_before_it(tmp_path):
    """The text of the pages read before is kept, so an early page that only mentions the firm
    in its text still gets the name that a later page reads for certain."""
    t = mixed_template()
    t.add_variable("Not")  # a label to look for, so the whole page is read
    t.add_section("Not", Section(1, (0, 0, 200, 280),
                                 anchor=Anchor(["Aciklama"], None, (0, 0, 40, 8))))
    name = "ALFA GIDA SANAYI LTD. ŞTİ."
    pages = [{}] * 4 + [{"Ünvan": name, "Sicil": "1111111111"}] * 2

    class Texts(DyingEngine):
        def read_page(self, image):
            return [Word(w, (100 + 90 * n, 900, 180 + 90 * n, 930), 0.9)
                    for n, w in enumerate(f"sayin {name}".split())]

    options = SplitOptions(fast=False, workers=1)
    job, ids, page_image = batch(pages)
    whole = Texts(pages)
    read_runs(job, t, ids, page_image, whole, options)
    lost, _, _ = batch(pages)
    with pytest.raises(Killed):
        read_runs(lost, t, ids, page_image, Texts(pages, whole.reads // 2), options,
                  journal=journal_of(tmp_path))
    again, _, _ = batch(pages)
    read_runs(again, t, ids, page_image, Texts(pages), options, journal=journal_of(tmp_path))
    assert again.page_values == job.page_values
    assert any(len(v) > len(t.variables) for v in job.page_values.values())  # a mention
