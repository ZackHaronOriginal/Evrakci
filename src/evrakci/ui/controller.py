"""One controller per open job: every edit goes through the core, can be undone, and is saved."""

from __future__ import annotations

import weakref
from collections.abc import Callable, Iterable

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QUndoCommand, QUndoStack

from evrakci.pipeline import review
from evrakci.pipeline.cuts import Document, compute_documents, cut_kinds
from evrakci.pipeline.job import (
    Job,
    apply_page_sizes,
    carry_page_readings,
    carry_page_sizes,
    edit_snapshot,
    job_from_dict,
    job_to_dict,
)
from evrakci.pipeline.plan import ApplyResult, PlanError, apply_plan
from evrakci.pipeline.store import JobStore
from evrakci.ui.saver import JobSaver


def _turkish(error: Exception) -> str:
    """A short Turkish message for an error raised by the core."""
    text = str(error).strip("'\"")
    if isinstance(error, KeyError):
        if "/" in text:
            return f"Sayfa bulunamadı: {text}"
        return f"Bulunamadı: {text}"
    if "already cuts" in text or "cut already" in text:
        return "Bu sayfanın önünde zaten bir kesim var."
    if "no uncertain mark" in text:
        return "Bu sayfada onaylanacak belirsiz bir kesim yok."
    if "no cut" in text:
        return "Bu sayfanın önünde kaldırılacak kesim yok."
    if "every_n" in text:
        return "Sayfa sayısı en az 1 olmalı."
    if "rotation" in text:
        return "Döndürme 90 derecenin katı olmalı."
    return f"Yapılamadı: {text}"


class _Snapshot(QUndoCommand):
    """An applied edit, stored as the whole job before and after it, without the page readings
    (`edit_snapshot`: machine data, kept as they are by every restore)."""

    MERGE_ID = 7101  # steps of one group that follow each other become one (a read in batches)

    def __init__(self, controller: JobController, text: str, before: dict, after: dict,
                 merge: int | None = None) -> None:
        super().__init__(text)
        self._ref = weakref.ref(controller)
        self._before = before
        self._after = after
        self._first = True
        self._merge = merge

    def id(self) -> int:
        return -1 if self._merge is None else self.MERGE_ID

    def mergeWith(self, other) -> bool:  # noqa: N802
        """The step pushed right after this one, of the same group (nothing between): one step
        from this step's start to the other's end. Only adjacent steps of one group are ever
        merged, so Geri al goes back exactly to where the group began."""
        if not isinstance(other, _Snapshot) or other._merge != self._merge:
            return False
        self._after = other._after
        return True

    def redo(self) -> None:
        if self._first:  # the edit is already applied when the command is pushed
            self._first = False
            return
        self._ref()._restore(self._after)

    def undo(self) -> None:
        self._ref()._restore(self._before)


FROZEN_REASON = "İş siliniyor"  # an existing title: shown when a frozen job refuses a change


class _GuardedStack(QUndoStack):
    """The job's undo stack: while the job is being deleted it neither undoes nor redoes
    (memory and disk must not part), and says why."""

    def __init__(self, controller: JobController) -> None:
        super().__init__(controller)
        self._ref = weakref.ref(controller)

    @property
    def _controller(self):
        return self._ref()

    def _refused(self) -> bool:
        """While the job is being deleted, or a Değerler read runs (its readings would be
        lost or made stale), no undo, redo or jump in the history: whatever route asks."""
        controller = self._controller
        if controller.frozen:
            controller.status.emit(FROZEN_REASON)
            return True
        if controller.reading:
            from evrakci.ui.refusals import READING_NOW

            controller.status.emit(READING_NOW)
            return True
        return False

    def undo(self) -> None:
        if not self._refused():
            super().undo()

    def redo(self) -> None:
        if not self._refused():
            super().redo()

    def setIndex(self, index: int) -> None:  # noqa: N802
        if not self._refused():
            super().setIndex(index)

    def canUndo(self) -> bool:
        return super().canUndo() and not self._controller.frozen and not self._controller.reading

    def canRedo(self) -> bool:
        return super().canRedo() and not self._controller.frozen and not self._controller.reading


class JobController(QObject):
    job_changed = Signal()
    status = Signal(str)
    save_failed = Signal(str)  # the write failed; the edit stays in memory
    saving = Signal()  # a write is pending long enough to say "Kaydediliyor…"
    saved = Signal()  # nothing is pending and the file on disk is the job

    def __init__(self, store: JobStore, job: Job, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.store = store
        self.job = job
        self.reading = False  # a Değerler read runs: no undo or redo (its steps are pending)
        self.frozen = False  # while the job's folder is deleted: no edit, no save (rule 5)
        # Write-behind: edits hand a snapshot to the saver, the one writer of the job file.
        # It has no parent: its writer thread may outlive the controller by one write.
        self.saver = JobSaver(store)
        self.saver.saving.connect(self.saving)
        self.saver.saved.connect(self.saved)
        self.saver.failed.connect(self._write_failed)
        self.undo_stack = _GuardedStack(self)
        self._documents: list[Document] | None = None
        self._kinds: dict[str, str] | None = None

    # Reading
    def documents(self) -> list[Document]:
        if self._documents is None:
            self._documents = compute_documents(self.job)
        return self._documents

    def cut_kinds(self) -> dict[str, str]:
        if self._kinds is None:
            self._kinds = cut_kinds(self.job)
        return self._kinds

    # Edits
    def apply_filter(self, page_ids: Iterable[str], every_n: int) -> bool:
        ids = list(page_ids)
        return self._edit(f"Filtre: her {every_n} sayfa", lambda j: j.apply_filter(ids, every_n))

    def remove_filter(self, page_ids: Iterable[str]) -> bool:
        ids = list(page_ids)
        return self._edit("Filtreyi kaldır", lambda j: j.remove_filter(ids))

    def remove_template(self, page_ids: Iterable[str]) -> bool:
        ids = list(page_ids)
        return self._edit("Şablonu kaldır", lambda j: j.remove_template(ids))

    def restore_empty(self, page_ids: Iterable[str]) -> bool:
        ids = list(page_ids)
        return self._edit("Boş sayfayı geri getir",
                          lambda j: [j.restore_empty(pid) for pid in ids])

    def add_cut(self, pid: str) -> bool:
        return self._edit("Kesim ekle", lambda j: j.add_cut(pid))

    def remove_cut(self, pid: str) -> bool:
        return self._edit("Kesimi kaldır", lambda j: j.remove_cut(pid))

    def confirm_marks(self, page_ids: Iterable[str]) -> bool:
        ids = list(page_ids)
        return self._edit("Kesimi onayla", lambda j: [j.confirm_mark(pid) for pid in ids])

    def apply_template(self, page_ids: Iterable[str], template_id: str) -> bool:
        ids = list(page_ids)
        return self._edit("Şablon uygula", lambda j: j.apply_template(ids, template_id))

    def rotate(self, pid: str, degrees: int) -> bool:
        return self._edit("Döndür", lambda j: j.rotate(pid, degrees))

    def delete_page(self, pid: str) -> bool:
        return self._edit("Sayfayı sil", lambda j: j.delete_page(pid))

    def undelete_page(self, pid: str) -> bool:
        return self._edit("Sayfayı geri al", lambda j: j.undelete_page(pid))

    def set_drop_empty(self, value: bool) -> bool:
        def apply(job: Job) -> None:
            job.drop_empty = value

        return self._edit("Boş sayfaları at", apply)

    def set_value(self, document: Document, key: str, text: str, required: bool = False) -> bool:
        """True when the value was stored as typed; False when it did not land, or a required
        value was emptied (it waits in Kontrol instead)."""
        stored: list[bool] = []

        def apply(job: Job) -> None:
            stored.append(review.set_value(job, document, key, text, required))

        return self._edit("Değeri düzelt", apply) and all(stored)

    def accept_suggestion(self, document: Document, key: str) -> bool:
        return self._edit("Öneriyi kabul et", lambda j: review.accept_suggestion(j, document, key))

    def apply_group_plan(self, template, plan: dict, lists=None) -> tuple[ApplyResult | None, str]:
        """Content grouping: the plan applied as one undoable step "Değere göre bölündü".
        Returns (result, "") or (None, the Turkish reason it was refused; nothing changed)."""
        outcome: list[ApplyResult] = []
        refusal: list[str] = []

        def change(job: Job) -> None:
            try:
                outcome.append(apply_plan(job, template, plan, lists))
            except PlanError as error:  # every check comes before the first change
                refusal.append(str(error))

        if not self._edit("Değere göre bölündü", change):
            return None, ""  # the edit said why on `status`
        return (outcome[0], "") if outcome else (None, refusal[0])

    def store_page_values(self, values: dict, sources: dict) -> None:
        """Keep page readings (`Job.page_values`) made by a worker. Readings are not edits: no
        undo step, the job is saved and the views refresh. A page given values without a source
        (it could not be read) loses any older source, so the next read tries it again."""
        if self.frozen or not values:
            return
        self.job.page_values.update(values)
        for pid in values.keys() - sources.keys():
            self.job.page_value_sources.pop(pid, None)
        self.job.page_value_sources.update(sources)
        self._changed()

    def run(self, text: str, change: Callable[[Job], None], merge: int | None = None) -> bool:
        """Any other core change (for example, recording read values) as one undoable edit.
        `merge`: a group number; steps of one group pushed one right after the other become
        one step (a read stored in batches is still one step). Another group, or any other
        step in between, keeps them apart."""
        return self._edit(text, change, merge)

    def undo(self) -> None:
        self.undo_stack.undo()

    def redo(self) -> None:
        self.undo_stack.redo()

    # Internals
    def save_now(self) -> None:
        """Hand the job as it is now to the saver, even if nothing changed (Ctrl+S, before an
        export: the write also marks the job as in use). `saver.when_idle` tells when it is on
        disk."""
        if not self.frozen:
            self.saver.submit(self.job.id, job_to_dict(self.job))

    def freeze(self) -> None:
        """Stop edits and saves (the job is being deleted in a worker)."""
        self.frozen = True
        self.saver.frozen = True
        self.undo_stack.indexChanged.emit(self.undo_stack.index())  # menus re-read canUndo

    def unfreeze(self) -> None:
        self.frozen = False
        self.saver.frozen = False
        self.undo_stack.indexChanged.emit(self.undo_stack.index())

    def _edit(self, text: str, change: Callable[[Job], None], merge: int | None = None) -> bool:
        if self.frozen:
            self.status.emit(FROZEN_REASON)
            return False
        before = edit_snapshot(self.job)
        readings = dict(self.job.page_values), dict(self.job.page_value_sources)
        try:
            change(self.job)
        except (ValueError, KeyError, IndexError) as error:
            self._restore(before, notify=False)  # a half-applied change never stays
            self.job.page_values, self.job.page_value_sources = readings
            self.status.emit(_turkish(error))
            return False
        after = edit_snapshot(self.job)
        if after == before:
            return True
        self.undo_stack.push(_Snapshot(self, text, before, after, merge))
        self._changed()  # the saved file keeps the page readings the snapshots leave out
        return True

    def fill_page_sizes(self, sizes: dict[str, tuple[float, float]]) -> int:
        """Housekeeping: the sizes read from the batch files of an older job. Not an edit, so
        no undo step; the job is saved and the views refresh. Returns how many pages got one."""
        if self.frozen:
            return 0
        filled = apply_page_sizes(self.job, sizes)
        if filled:
            self._changed()
        return filled

    def _restore(self, data: dict, notify: bool = True) -> None:
        """Back (or forward) to an undo step's job. What the machine filled in since stays: page
        sizes read later, and the page readings (never in a step)."""
        restored = job_from_dict(data)
        carry_page_sizes(self.job, restored)
        carry_page_readings(self.job, restored)
        self.job.__dict__.update(restored.__dict__)  # views keep the same Job object
        if notify:
            self._changed()

    def _changed(self, snapshot: dict | None = None) -> None:
        """The job changed: views refresh and a snapshot goes to the saver (never written here).
        `snapshot` is the job as a dict that nobody changes afterwards (the undo stack's own
        copy); without one it is made now."""
        self._documents = None
        self._kinds = None
        if not self.frozen:
            self.saver.submit(self.job.id, snapshot if snapshot is not None
                              else job_to_dict(self.job))
        self.job_changed.emit()

    def _write_failed(self, message: str) -> None:
        """The saver could not write (reported after the views refreshed, so it stays shown)."""
        self.status.emit(f"Kaydedilemedi: {message}")
        self.save_failed.emit(message)
