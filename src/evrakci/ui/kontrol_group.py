"""Değere göre böl…: read the pages with a template, group them by the template's key values and
apply the result as one undo step (spec section 10).

The dialog only orchestrates. Reading runs in a worker on a copy of the job (`runs.read_pages`
writes into the job it is given); what it read is carried back on the window thread
(`JobController.store_page_values`, not an edit). `plan.build_plan` makes the plan on the window
thread, `plan.summary_text` says what it holds and "Uygula" hands it to
`JobController.apply_group_plan`. Cancelling keeps what was read: reading is the slow part.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping, Sequence

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from evrakci.pipeline.job import job_from_dict, job_to_dict, parse_page_id
from evrakci.pipeline.ocr.engine import EngineUnavailable
from evrakci.pipeline.plan import build_plan, summary_text
from evrakci.pipeline.render import render_page
from evrakci.pipeline.runs import failed_text, read_pages
from evrakci.pipeline.templates.label_lists import lists_of
from evrakci.pipeline.templates.model import Template, template_revision
from evrakci.ui import theme
from evrakci.ui.controller import JobController
from evrakci.ui.workers import Task, start

NO_KEYS_TEXT = ("Bu şablonda gruplama anahtarı işaretli değil. Şablonlar sekmesinde değişkeni "
                "seçip \"Gruplama anahtarı\" kutusunu işaretleyin.")


class GroupDialog(QDialog):
    """Pages and a template in, `N belge, M belirsiz kesim` out; Uygula applies it."""

    def __init__(self, controller: JobController, templates: Mapping[str, Template],
                 page_ids: Sequence[str], default_template: str | None,
                 engine: Callable[[], object] | None = None,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        m = theme.manager()
        self.controller = controller
        self._templates = dict(templates)
        self._lists = lists_of(templates)  # shared label lists, for reading and revisions
        self._page_ids = list(page_ids)
        self._engine_factory = engine
        self.plan: dict | None = None
        self.result = None  # the ApplyResult once applied
        self.task: Task | None = None
        self._stop = threading.Event()
        self._copy = None  # the job copy the worker reads into
        self._failed: dict[str, str] = {}  # pages the last read could not read (page id -> why)

        self.setWindowTitle("Değere göre böl")
        self.setAccessibleName("Değere göre böl")
        col = QVBoxLayout(self)
        col.setContentsMargins(*(m.size("s6"),) * 4)
        col.setSpacing(m.size("s2"))
        intro = QLabel(f"{len(self._page_ids)} sayfa okunur; anahtar değeri değişen sayfada yeni "
                       "belge başlar.")
        intro.setWordWrap(True)
        col.addWidget(intro)
        col.addSpacing(m.size("s2"))
        label = QLabel("Şablon")
        self.combo = QComboBox()
        self.combo.setAccessibleName("Şablon")
        label.setBuddy(self.combo)
        for template_id, template in sorted(self._templates.items(), key=lambda kv: kv[1].name):
            self.combo.addItem(template.name, template_id)
        if default_template is not None:
            self.combo.setCurrentIndex(max(0, self.combo.findData(default_template)))
        col.addWidget(label)
        col.addWidget(self.combo)
        self.keys = QLabel()
        self.keys.setWordWrap(True)
        self.keys.setProperty("textRole", "secondary")
        col.addWidget(self.keys)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.hide()
        self.progress_label = QLabel()
        self.progress_label.hide()
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setAccessibleName("Özet")
        self.error = QLabel()
        self.error.setWordWrap(True)
        self.error.setProperty("textRole", "error")
        self.error.setAccessibleName("Hata")
        for widget in (self.progress, self.progress_label, self.summary, self.error):
            col.addWidget(widget)
        col.addSpacing(m.size("s4"))
        row = QHBoxLayout()
        row.addStretch(1)
        self.cancel = QPushButton("Vazgeç")
        self.cancel.clicked.connect(self.reject)
        self.read = QPushButton("Oku ve böl")
        self.read.clicked.connect(self.start_read)
        self.apply = QPushButton("Uygula")
        self.apply.setProperty("variant", "primary")
        self.apply.clicked.connect(self.apply_plan)
        for button in (self.cancel, self.read, self.apply):
            row.addWidget(button)
        col.addLayout(row)
        self.combo.currentIndexChanged.connect(self._template_changed)
        self._template_changed()

    # -- state ----------------------------------------------------------------------------------
    def template(self) -> Template | None:
        return self._templates.get(self.combo.currentData())

    def running(self) -> bool:
        return self.task is not None

    def _template_changed(self, *_args) -> None:
        """A new template: the keys are shown and an earlier plan no longer fits."""
        self.plan = None
        self.summary.clear()
        self.error.clear()
        template = self.template()
        keys = [v.name for v in template.group_keys()] if template is not None else []
        if keys:
            self.keys.setText("Gruplama anahtarları: " + ", ".join(keys))
        else:
            self.keys.setText(NO_KEYS_TEXT)
        self._sync()

    def _sync(self) -> None:
        busy = self.running()
        template = self.template()
        has_keys = template is not None and bool(template.group_keys())
        self.combo.setEnabled(not busy)
        self.read.setEnabled(has_keys and not busy)
        self.apply.setEnabled(has_keys and not busy and self.plan is not None)
        self.read.setDefault(self.plan is None)
        self.apply.setDefault(self.plan is not None)
        self.cancel.setText("Durdur" if busy else "Vazgeç")
        self.progress.setVisible(busy)
        self.progress_label.setVisible(busy)

    # -- reading --------------------------------------------------------------------------------
    def _engine(self):
        if self._engine_factory is not None:
            return self._engine_factory()
        from evrakci.ui.ocr_engine import LazyEngine

        return LazyEngine()  # the real one is made in the worker, at its first use

    def start_read(self) -> None:
        template = self.template()
        if template is None or not template.group_keys() or self.running():
            return
        self.plan = None
        self.summary.clear()
        self.error.clear()
        engine = self._engine()
        job = self.controller.job
        copy = job_from_dict(job_to_dict(job))  # read_pages writes into the job it is given
        files = self.controller.store.batch_files(job)
        rotations = dict(job.rotations)
        page_ids = list(self._page_ids)
        self._copy = copy
        self._stop.clear()
        stop = self._stop
        failed = self._failed = {}

        def page_image(pid: str):
            batch_id, index = parse_page_id(pid)
            return render_page(files[batch_id], index, rotations.get(pid, 0))

        def run(progress):
            reason = engine.available()  # the probe can be slow: here, not on the window thread
            if reason:
                raise EngineUnavailable(reason)
            result = read_pages(copy, template, page_ids, page_image, engine,
                                progress=progress, should_stop=stop.is_set, lists=self._lists)
            failed.update(result.failed)
            return not stop.is_set()

        self.task = Task(run)
        self.task.signals.progress.connect(self._progress)
        self.task.signals.done.connect(self._read_done)
        self.task.signals.failed.connect(self._read_failed)
        self.task.signals.cancelled.connect(self._read_stopped)
        self.progress.setRange(0, max(1, len(page_ids)))
        self.progress.setValue(0)
        self.progress_label.setText(f"Okunuyor: 0 / {len(page_ids)} sayfa")
        self._sync()
        start(self.task)

    def _progress(self, done: int, total: int) -> None:
        self.progress.setRange(0, max(1, total))
        self.progress.setValue(done)
        self.progress_label.setText(f"Okunuyor: {done} / {total} sayfa")

    def _keep_reading(self) -> None:
        """Carry what the worker read into the job (not an edit; kept if nothing is applied)."""
        copy, self._copy = self._copy, None
        template = self.template()
        if copy is None or template is None:
            return
        source = (template.id, template_revision(template, self._lists))
        read = [pid for pid in self._page_ids if copy.page_value_sources.get(pid) == source
                and pid in copy.page_values]
        # Pages that failed are kept as unreadable, without a source: the next read retries them.
        failed = [pid for pid in self._failed if pid in copy.page_values]
        self.controller.store_page_values({pid: copy.page_values[pid] for pid in read + failed},
                                          {pid: source for pid in read})

    def _finished(self) -> None:
        self.task = None
        self._sync()

    def _read_done(self, finished: bool) -> None:
        self._keep_reading()
        self._finished()
        if not finished:
            self._stopped_text()
            return
        template = self.template()
        job = self.controller.job
        plan = build_plan(job, template, self._page_ids, {b.id: b.file_name for b in job.batches},
                          self._lists)
        self.plan = plan
        self.summary.setText(summary_text(plan))
        if self._failed:
            self.error.setText(f"{failed_text(job, self._failed)}. Yeniden okutunca yalnızca "
                               "bunlar yeniden denenir.")
        self._sync()

    def _stopped_text(self) -> None:
        self.error.setText("Okuma durduruldu. Okunan sayfalar saklandı; yeniden başlatınca "
                           "kaldığı yerden sürer.")

    def _read_stopped(self) -> None:
        self._keep_reading()
        self._finished()
        self._stopped_text()

    def _read_failed(self, message: str) -> None:
        self._keep_reading()
        self._finished()
        self.error.setText(f"Okunamadı: {message}")

    # -- applying -------------------------------------------------------------------------------
    def apply_plan(self) -> None:
        template = self.template()
        if template is None or self.plan is None or self.running():
            return
        result, refusal = self.controller.apply_group_plan(template, self.plan, self._lists)
        if result is None:
            self.error.setText(refusal or "Değişiklik uygulanamadı.")
            return
        self.result = result
        self.accept()

    def reject(self) -> None:
        """Vazgeç closes; while reading it stops the read first (Durdur) and keeps the dialog
        until the worker is done, so what was read is not lost."""
        if self.running():
            self._stop.set()
            self.cancel.setEnabled(False)
            self.progress_label.setText("Durduruluyor…")
            return
        super().reject()

    def done(self, code: int) -> None:  # noqa: D102
        if self.running():
            self._stop.set()
        super().done(code)


__all__ = ["NO_KEYS_TEXT", "GroupDialog"]
