import json

import pytest
from fakes import job_from_kinds
from saving import wait_saved

from evrakci.pipeline.cuts import compute_documents, record_values
from evrakci.pipeline.job import job_to_dict
from evrakci.pipeline.store import JobStore
from evrakci.pipeline.templates.values import VariableValue
from evrakci.ui.controller import JobController


@pytest.fixture
def ctl(qapp, tmp_path):
    job = job_from_kinds({"a": "ppqpppep"})
    store = JobStore(tmp_path)
    store.save(job)
    return JobController(store, job)


def _saved(ctl):
    wait_saved(ctl)  # the write is behind the edit (write-behind saver)
    return json.loads((ctl.store.root / ctl.job.id / "job.json").read_text(encoding="utf-8"))


EDITS = [
    lambda c: c.apply_filter(["a/3", "a/4", "a/5", "a/6"], 2),
    lambda c: c.add_cut("a/1"),
    lambda c: c.remove_cut("a/2"),
    lambda c: c.apply_template(["a/0", "a/1"], "t1"),
    lambda c: c.rotate("a/4", 90),
    lambda c: c.delete_page("a/5"),
    lambda c: c.set_drop_empty(True),
]


@pytest.mark.parametrize("edit", EDITS)
def test_each_edit_undoes_and_redoes_exactly_and_saves(ctl, edit):
    before = job_to_dict(ctl.job)
    edit(ctl)
    after = job_to_dict(ctl.job)
    assert after != before
    assert _saved(ctl) == after
    ctl.undo()
    assert job_to_dict(ctl.job) == before
    assert _saved(ctl) == before
    ctl.redo()
    assert job_to_dict(ctl.job) == after
    assert _saved(ctl) == after


def test_undelete_is_its_own_undoable_edit(ctl):
    ctl.delete_page("a/5")
    ctl.undelete_page("a/5")
    assert "a/5" not in ctl.job.deleted
    ctl.undo()
    assert "a/5" in ctl.job.deleted


def test_core_error_becomes_turkish_message_and_changes_nothing(ctl, qtbot):
    before = job_to_dict(ctl.job)
    with qtbot.waitSignal(ctl.status) as signal:
        ctl.add_cut("a/2")  # a QR page already cuts
    assert job_to_dict(ctl.job) == before
    assert not ctl.undo_stack.canUndo()
    assert "kesim" in signal.args[0].lower()


def test_unknown_page_error_is_turkish(ctl, qtbot):
    with qtbot.waitSignal(ctl.status) as signal:
        ctl.rotate("zz/9", 90)
    assert "sayfa" in signal.args[0].lower()


def test_documents_follow_edits_and_job_changed_fires(ctl, qtbot):
    assert ctl.documents() == compute_documents(ctl.job)
    with qtbot.waitSignal(ctl.job_changed):
        ctl.add_cut("a/1")
    assert ctl.documents() == compute_documents(ctl.job)
    assert ctl.documents()[0].page_ids == ("a/0",)


def test_set_value_marks_edited_and_undoes(ctl):
    ctl.apply_template(["a/0", "a/1"], "t1")
    doc = ctl.documents()[0]
    flagged = VariableValue("48Z13", 0.3, None, True, "48213", (), False)
    record_values(ctl.job, doc, "t1", {"k": flagged})
    ctl.set_value(doc, "k", "48213")
    assert ctl.job.values["a/0"]["k"].edited is True
    ctl.undo()
    assert ctl.job.values["a/0"]["k"].value == "48Z13"


def test_accept_suggestion_undoes(ctl):
    ctl.apply_template(["a/0", "a/1"], "t1")
    doc = ctl.documents()[0]
    flagged = VariableValue("48Z13", 0.3, None, True, "48213", (), False)
    record_values(ctl.job, doc, "t1", {"k": flagged})
    ctl.accept_suggestion(doc, "k")
    assert ctl.job.values["a/0"]["k"].value == "48213"
    ctl.undo()
    assert ctl.job.values["a/0"]["k"].value == "48Z13"


def test_a_dropped_controller_dies_by_refcount_on_the_window_thread(qapp, tmp_path):
    """B-089: the controller, its undo stack and its saver must not wait for the cyclic GC,
    which may run on a worker thread and free Qt objects there (CI segfault)."""
    import gc
    import weakref

    job = job_from_kinds({"a": "ppqpppep"})
    store = JobStore(tmp_path)
    store.save(job)
    controller = JobController(store, job)
    assert controller.add_cut("a/1")  # pushes an undo command
    wait_saved(controller)
    refs = [weakref.ref(controller), weakref.ref(controller.undo_stack),
            weakref.ref(controller.saver)]
    was_enabled = gc.isenabled()
    gc.disable()
    try:
        del controller
        assert [r() for r in refs] == [None, None, None]
    finally:
        if was_enabled:
            gc.enable()


def _page_readings(ctl):
    """Readings for every page that ends up in a document, as a grouping read stores them."""
    from evrakci.pipeline.templates.model import Template

    template = Template("t9", "Grup")
    template.add_variable("VKN")
    template.set_group_key("VKN", True)
    key = template.variables[0].key
    pids = [pid for d in compute_documents(ctl.job) for pid in d.page_ids]
    values = {pid: {key: VariableValue("AAAA", 0.9, 0, False)} for pid in pids}
    return template, pids, values, {pid: ("t9", "r") for pid in pids}


def test_undo_keeps_page_readings_they_are_machine_data_not_edits(ctl):
    from evrakci.pipeline.plan import build_plan

    ctl.add_cut("a/1")
    template, pids, values, sources = _page_readings(ctl)
    ctl.store_page_values(values, sources)
    plan = build_plan(ctl.job, template, pids, {})
    result, refusal = ctl.apply_group_plan(template, plan)
    assert result is not None, refusal
    for command in (ctl.undo_stack.command(i) for i in range(ctl.undo_stack.count())):
        assert "page_values" not in command._before and "page_values" not in command._after
        assert "page_value_sources" not in command._before
    ctl.undo()
    ctl.undo()  # back past the read to before the cut
    assert "a/1" not in ctl.job.manual_cuts
    assert ctl.job.page_values == values and ctl.job.page_value_sources == sources
    saved = _saved(ctl)
    assert set(saved["page_values"]) == set(values)
    assert set(saved["page_value_sources"]) == set(pids)
    ctl.redo()
    assert ctl.job.page_values == values and "page_values" in _saved(ctl)


def test_a_failed_edit_keeps_the_page_readings(ctl, qtbot):
    _template, _pids, values, sources = _page_readings(ctl)
    ctl.store_page_values(values, sources)
    with qtbot.waitSignal(ctl.status):
        ctl.add_cut("a/2")  # a QR page already cuts
    assert ctl.job.page_values == values and ctl.job.page_value_sources == sources


def test_rotating_drops_the_page_reading_and_undo_does_not_bring_it_back(ctl):
    _template, _pids, values, sources = _page_readings(ctl)
    ctl.store_page_values(values, sources)
    ctl.rotate("a/0", 90)
    assert "a/0" not in ctl.job.page_values
    ctl.undo()  # the reading was of the turned page: it is read again, never guessed back
    assert "a/0" not in ctl.job.page_values and "a/0" not in ctl.job.page_value_sources
    assert "a/0" not in _saved(ctl)["page_values"] and "a/1" in _saved(ctl)["page_values"]
