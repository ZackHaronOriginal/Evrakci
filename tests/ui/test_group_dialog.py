"""Değere göre böl… in Kontrol (Task 7b): the dialog, its one undo step, and the value cuts and
uncertain marks on the timeline."""
from __future__ import annotations

import threading

import pytest
from fakes import job_from_kinds, make_pdf, text_page
from PIL import Image
from PySide6.QtCore import Qt

from evrakci.pipeline.job import GroupMark
from evrakci.pipeline.ocr.engine import EngineUnavailable, Reading
from evrakci.pipeline.runs import read_pages
from evrakci.pipeline.store import JobStore
from evrakci.pipeline.templates.model import Section
from evrakci.pipeline.templates.store import TemplateStore
from evrakci.ui import kontrol_group, kontrol_paint
from evrakci.ui.controller import JobController
from evrakci.ui.kontrol import KontrolScreen
from evrakci.ui.kontrol_group import NO_KEYS_TEXT, GroupDialog
from evrakci.ui.timeline import Roles


class FakeEngine:
    """Reads the given texts, one per region read, in order (a page is one region read)."""

    def __init__(self, texts, gate=None):
        self.texts = list(texts)
        self.gate = gate

    def available(self):
        return None

    def read_region(self, image):
        if self.gate is not None:
            self.gate()
        return Reading(self.texts.pop(0), 0.95)


@pytest.fixture
def setup(qtbot, tmp_path):
    pdf = make_pdf(tmp_path / "b1.pdf", [text_page(c) for c in "ABCDEF"])
    store = JobStore(tmp_path / "jobs")
    job = job_from_kinds({"b1": "pppppp"})
    target = store.batch_file(job, job.batches[0])
    target.parent.mkdir(parents=True)
    target.write_bytes(pdf.read_bytes())
    store.save(job)
    ctl = JobController(store, job)
    templates = TemplateStore(tmp_path / "tpl")
    template = templates.create("Sicil")
    template.add_variable("Sicil_No", required=True)
    template.add_section("Sicil_No", Section(1, (10, 10, 60, 20)))
    template.set_group_key("Sicil_No", True)
    template.set_pattern("{Sicil_No}")
    templates.save(template)
    screen = KontrolScreen(ctl, None, templates=lambda: {t.id: t for t in templates.list()})
    qtbot.addWidget(screen)
    screen.resize(1366, 640)
    screen.show()
    return screen, ctl, templates, template


def _idle(qtbot, dialog):
    qtbot.waitUntil(lambda: not dialog.running(), timeout=20000)


def _drive(qtbot, monkeypatch, then=None):
    """Make the dialog run itself: read, wait for the plan, then `then(dialog)` (default: apply)."""
    seen = []

    def exec_(dialog):
        seen.append(dialog)
        dialog.read.click()
        if then is not None:
            then(dialog)
        else:
            qtbot.waitUntil(lambda: not dialog.running(), timeout=20000)
            if dialog.plan is not None:
                dialog.apply.click()
        return dialog.result is not None

    monkeypatch.setattr(GroupDialog, "exec", exec_)
    return seen


def test_the_dialog_reads_groups_and_applies_as_one_undo_step(qtbot, monkeypatch, setup):
    screen, ctl, _templates, template = setup
    screen.engine = lambda: FakeEngine(["1111", "1111", "2222", "2222", "3333", "3333"])
    seen = _drive(qtbot, monkeypatch)
    assert len(ctl.documents()) == 1 and not ctl.job.group_marks
    screen.group_by_value()
    dialog = seen[0]
    assert dialog.summary.text() == "3 belge, 0 belirsiz kesim"
    assert [list(d.page_ids) for d in ctl.documents()] == [["b1/0", "b1/1"], ["b1/2", "b1/3"],
                                                     ["b1/4", "b1/5"]]
    assert ctl.cut_kinds()["b1/2"] == "deger" and ctl.cut_kinds()["b1/4"] == "deger"
    assert ctl.undo_stack.undoText() == "Değere göre bölündü"
    assert ctl.undo_stack.count() == 1  # the readings are not an edit
    ctl.undo()
    assert len(ctl.documents()) == 1 and not ctl.job.group_marks
    assert ctl.job.templates == []
    assert len(ctl.job.page_values) == 6  # reading is the slow part: kept
    ctl.redo()
    assert len(ctl.documents()) == 3 and ctl.job.group_marks["b1/2"].cut
    assert ctl.job.templates[0].template_id == template.id


def test_undo_restores_the_cuts_and_marks_that_were_there(qtbot, monkeypatch, setup):
    screen, ctl, _templates, _template = setup
    ctl.add_cut("b1/3")
    mark = GroupMark("benzer", "x", False)
    ctl.run("işaret", lambda j: j.set_group_marks(["b1/1"], {"b1/1": mark}))
    before = (set(ctl.job.manual_cuts), dict(ctl.job.group_marks))
    screen.engine = lambda: FakeEngine(["1111", "1111", "2222", "2222", "2222", "2222"])
    _drive(qtbot, monkeypatch)
    screen.group_by_value()
    assert ctl.job.group_marks["b1/2"].cut and "b1/1" not in ctl.job.group_marks  # replaced
    assert ctl.job.manual_cuts == {"b1/3"}  # staff's own cut stays
    ctl.undo()
    assert (set(ctl.job.manual_cuts), dict(ctl.job.group_marks)) == before


def test_no_key_marked_disables_the_buttons_and_says_how_to_mark_one(qtbot, setup):
    screen, ctl, templates, template = setup
    template.set_group_key("Sicil_No", False)
    templates.save(template)
    dialog = GroupDialog(ctl, {template.id: template}, ctl.job.ordered_page_ids(), template.id,
                         lambda: FakeEngine([]), screen)
    qtbot.addWidget(dialog)
    assert dialog.keys.text() == NO_KEYS_TEXT and "Şablonlar" in NO_KEYS_TEXT
    assert not dialog.apply.isEnabled() and not dialog.read.isEnabled()


def test_a_key_template_lists_its_keys_and_reads_before_applying(qtbot, setup):
    screen, ctl, _templates, template = setup
    dialog = GroupDialog(ctl, {template.id: template}, ctl.job.ordered_page_ids(), template.id,
                         lambda: FakeEngine([]), screen)
    qtbot.addWidget(dialog)
    assert "Sicil_No" in dialog.keys.text()
    assert dialog.read.isEnabled() and not dialog.apply.isEnabled()  # nothing read yet


def test_the_screen_refuses_without_a_template(qtbot, setup):
    screen, ctl, _templates, _template = setup
    screen.templates = dict
    said = []
    ctl.status.connect(said.append)
    screen.group_by_value()
    assert said == ["Önce Şablonlar sekmesinde bir şablon oluşturun."]


def test_selection_limits_the_pages_and_the_applied_template_is_the_default(qtbot, monkeypatch,
                                                                            setup):
    screen, ctl, _templates, template = setup
    ctl.apply_template(["b1/2", "b1/3", "b1/4"], template.id)
    screen.timeline.select_row_set([2, 3, 4])
    screen.engine = lambda: FakeEngine(["1111", "2222", "2222"])
    seen = _drive(qtbot, monkeypatch, then=lambda d: _idle(qtbot, d))
    screen.group_by_value()
    dialog = seen[0]
    assert dialog._page_ids == ["b1/2", "b1/3", "b1/4"]
    assert dialog.combo.currentData() == template.id


def test_stopping_the_read_keeps_what_was_read(qtbot, monkeypatch, setup):
    screen, ctl, _templates, _template = setup
    reached, release = threading.Event(), threading.Event()

    def gate():
        reached.set()
        assert release.wait(20)

    screen.engine = lambda: FakeEngine(["1111"] * 6, gate)

    def stop(dialog):
        qtbot.waitUntil(reached.is_set, timeout=20000)
        dialog.reject()  # Durdur while reading: the dialog waits for the worker
        assert dialog.running()
        release.set()
        qtbot.waitUntil(lambda: not dialog.running(), timeout=20000)

    seen = _drive(qtbot, monkeypatch, then=stop)
    screen.group_by_value()
    dialog = seen[0]
    assert dialog.plan is None and not dialog.apply.isEnabled()
    assert "Okunan sayfalar saklandı" in dialog.error.text()
    assert 1 <= len(ctl.job.page_values) < 6  # the first page was in the engine when it stopped
    assert not ctl.job.group_marks and len(ctl.documents()) == 1


def test_a_read_that_was_killed_goes_on_from_the_journal(qtbot, monkeypatch, setup):
    """What the window left behind when it was killed: a journal, and a job without readings."""
    screen, ctl, _templates, template = setup
    ids = ctl.job.ordered_page_ids()
    journal = ctl.store.read_journal(ctl.job)
    other = ctl.store.load(ctl.job.id)
    read_pages(other, template, ids[:4], lambda _pid: Image.new("L", (800, 1100), 255),
               FakeEngine(["1111", "1111", "2222", "2222"]), journal=journal)
    assert journal.path.is_file() and not ctl.job.page_values
    monkeypatch.setattr(kontrol_group, "_last_options", kontrol_group.SplitOptions(fast=False))
    screen.engine = lambda: FakeEngine(["3333", "3333"])  # only the two pages left are read
    _drive(qtbot, monkeypatch)
    screen.group_by_value()
    assert [len(d.page_ids) for d in ctl.documents()] == [2, 2, 2]
    qtbot.waitUntil(lambda: not journal.path.exists(), timeout=20000)  # the job file has it all
    assert len(ctl.store.load(ctl.job.id).page_values) == 6


def test_an_engine_that_is_not_there_says_so_and_changes_nothing(qtbot, monkeypatch, setup):
    screen, ctl, _templates, _template = setup

    class Missing(FakeEngine):
        def available(self):
            return "Tesseract bulunamadı."

    screen.engine = lambda: Missing([])
    seen = _drive(qtbot, monkeypatch, then=lambda d: _idle(qtbot, d))
    screen.group_by_value()
    assert str(EngineUnavailable("Tesseract bulunamadı.")) in seen[0].error.text()
    assert not ctl.job.page_values and seen[0].plan is None


def test_a_refused_plan_shows_the_reason_and_changes_nothing(qtbot, monkeypatch, setup):
    screen, ctl, _templates, _template = setup
    ctl.apply_filter(["b1/0", "b1/1"], 2)
    before = len(ctl.documents())
    screen.engine = lambda: FakeEngine(["1111", "1111", "2222", "2222", "3333", "3333"])
    seen = _drive(qtbot, monkeypatch)
    screen.group_by_value()
    dialog = seen[0]
    assert "süzgeci var" in dialog.error.text() and dialog.result is None
    assert len(ctl.documents()) == before and not ctl.job.group_marks


# -- the timeline ------------------------------------------------------------------------------
def test_a_value_cut_is_drawn_like_a_manual_cut(qtbot, setup):
    screen, ctl, _templates, _template = setup
    ctl.run("böl", lambda j: j.set_group_marks(["b1/3"], {"b1/3": GroupMark("degisti", "", True)}))
    model = screen.model
    assert model.data(model.index(3), Roles.CUT) == "deger"
    assert kontrol_paint.CUT_ICONS["deger"] == kontrol_paint.CUT_ICONS["manual"]
    assert "deger" in kontrol_paint.HAND_CUTS
    first = next(g for g in model.groups() if g.first == 3)
    assert first.cut == "deger"
    assert "Değere göre" in kontrol_paint.CUT_WORDS["deger"]


def test_an_uncertain_page_is_marked_with_its_detail_in_the_tooltip(qtbot, setup):
    screen, ctl, _templates, _template = setup
    mark = GroupMark("benzer", "Ticaret_Sicil_No: 123 / 128", False)
    ctl.run("işaret", lambda j: j.set_group_marks(["b1/2"], {"b1/2": mark}))
    model = screen.model
    index = model.index(2)
    assert index.data(Roles.MARK) == "benzer" and model.index(1).data(Roles.MARK) is None
    tip = model.data(index, Qt.ItemDataRole.ToolTipRole)
    assert "Benzer değer: Ticaret_Sicil_No: 123 / 128" in tip
    assert "Benzer değer" not in model.data(model.index(1), Qt.ItemDataRole.ToolTipRole)
    # the document is a Kontrol document, like any other check
    assert any("belirsiz kesim" in checks for checks in screen.model.checks.values())


def test_a_certain_cut_has_no_uncertain_badge_but_a_tooltip(qtbot, setup):
    screen, ctl, _templates, _template = setup
    mark = GroupMark("degisti", "Sicil_No: 1111 / 2222", True)
    ctl.run("böl", lambda j: j.set_group_marks(["b1/3"], {"b1/3": mark}))
    index = screen.model.index(3)
    assert index.data(Roles.MARK) is None
    assert "Değer değişti: Sicil_No: 1111 / 2222" in screen.model.data(
        index, Qt.ItemDataRole.ToolTipRole)


def test_removing_and_adding_a_value_cut_uses_the_cut_commands(qtbot, setup):
    screen, ctl, _templates, _template = setup
    mark = GroupMark("karisik", "Sicil_No: 1 / 2", True)
    ctl.run("böl", lambda j: j.set_group_marks(["b1/3"], {"b1/3": mark}))
    assert len(ctl.documents()) == 2
    screen.timeline.select_row_set([3])
    screen.timeline.setCurrentIndex(screen.model.index(3))
    screen.merge_current()  # M on the second document: the cut goes, the mark says staff decided
    assert len(ctl.documents()) == 1
    assert ctl.job.group_marks["b1/3"] == GroupMark("kaldirildi", "Sicil_No: 1 / 2", False)
    assert screen.model.index(3).data(Roles.MARK) is None
    assert ctl.add_cut("b1/3")  # K again
    assert ctl.job.group_marks["b1/3"].reason == "elle" and ctl.job.group_marks["b1/3"].cut
    ctl.undo()
    assert ctl.job.group_marks["b1/3"].reason == "kaldirildi"


def test_a_page_that_cannot_be_read_is_counted_and_the_rest_is_grouped(qtbot, monkeypatch, setup):
    screen, ctl, _templates, _template = setup

    class Flaky(FakeEngine):
        def read_region(self, image):
            text = self.texts.pop(0)
            if text == "HATA":
                raise EngineUnavailable("Tesseract hata verdi")
            return Reading(text, 0.95)

    screen.engine = lambda: Flaky(["1111", "1111", "HATA", "1111", "2222", "2222"])
    seen = _drive(qtbot, monkeypatch, then=lambda d: _idle(qtbot, d))
    screen.group_by_value()
    dialog = seen[0]
    assert dialog.plan is not None and dialog.summary.text().startswith("2 belge")
    assert dialog.error.text().startswith("1 sayfa okunamadı: sayfa 3")
    assert ctl.job.page_values["b1/2"]  # kept as unreadable ...
    assert "b1/2" not in ctl.job.page_value_sources  # ... and tried again by the next read
    assert len(ctl.job.page_value_sources) == 5


@pytest.fixture(autouse=True)
def full_read_by_default():
    """The dialog tests read every page (their fake engine answers in call order); the fast
    split's own tests turn it on."""
    from evrakci.ui import kontrol_group

    saved = kontrol_group._last_options
    kontrol_group._last_options = kontrol_group.SplitOptions(fast=False)
    yield
    kontrol_group._last_options = saved


@pytest.fixture
def keep_fast_options():
    from evrakci.ui import kontrol_group

    saved = kontrol_group._last_options
    yield
    kontrol_group._last_options = saved


def test_hizli_bolme_reads_fewer_pages_and_gives_the_same_documents(qtbot, monkeypatch, setup,
                                                                    keep_fast_options):
    from evrakci.ui import kontrol_group

    screen, ctl, _templates, template = setup
    keys = ["11111111"] * 4 + ["22222222"] * 2
    rendered = []
    real = kontrol_group.render_page

    def render(path, index, rotation=0):
        rendered.append(index)
        return real(path, index, rotation)

    class ByPage(FakeEngine):
        def read_region(self, image):
            return Reading(keys[rendered[-1]], 0.95)

    monkeypatch.setattr(kontrol_group, "render_page", render)
    screen.engine = lambda: ByPage([])

    def fast_then_apply(dialog):
        dialog.fast.setChecked(True)
        dialog.bisect.setChecked(False)  # the step-by-step search, which max_span bounds
        dialog.max_span.setValue(1)
        dialog.read.click()
        qtbot.waitUntil(lambda: not dialog.running(), timeout=20000)
        dialog.apply.click()

    seen = []

    def exec_(dialog):
        seen.append(dialog)
        fast_then_apply(dialog)
        return dialog.result is not None

    monkeypatch.setattr(GroupDialog, "exec", exec_)
    screen.group_by_value()
    dialog = seen[0]
    assert dialog.fast_box.isVisibleTo(dialog)
    assert sorted(rendered) == [0, 1, 3, 4, 5]  # page 3 of 6 (index 2) was not read
    assert dialog.summary.text() == "2 belge, 0 belirsiz kesim · 5 / 6 sayfa okundu"
    assert [list(d.page_ids) for d in ctl.documents()] == [["b1/0", "b1/1", "b1/2", "b1/3"],
                                                     ["b1/4", "b1/5"]]
    assert "b1/2" not in ctl.job.page_values  # nothing stored for a page not read
    assert kontrol_group._last_options.fast and kontrol_group._last_options.max_span == 1
    again = GroupDialog(ctl, {template.id: template}, ctl.job.ordered_page_ids(), template.id,
                        lambda: FakeEngine([]), screen)
    qtbot.addWidget(again)
    assert again.fast.isChecked() and again.max_span.value() == 1  # remembered


def test_hizli_bolme_with_the_range_rule_is_on_by_default(qtbot, setup, keep_fast_options):
    from evrakci.ui import kontrol_group

    kontrol_group._last_options = kontrol_group.SplitOptions()
    screen, ctl, _templates, template = setup
    dialog = GroupDialog(ctl, {template.id: template}, ctl.job.ordered_page_ids(), template.id,
                         lambda: FakeEngine([]), screen)
    qtbot.addWidget(dialog)
    assert dialog.fast.isChecked() and dialog.bisect.isChecked()
    assert not dialog.max_span.isEnabled()  # a setting of the step-by-step search only
    assert dialog.options() == kontrol_group.SplitOptions()
