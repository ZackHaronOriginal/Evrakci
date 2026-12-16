# Content-based grouping Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Split a pile of one-page PDFs into documents by the values read from each page, vote values per document, and export, from the CLI (plan file) and from existing window screens.

**Architecture:** New Qt-free modules `pipeline/runs.py` (compare keys, per-page reading, grouping, vote), `pipeline/plan.py` (plan file build/serialise/apply) and `pipeline/inputs.py` (folder listing and sort). Additive fields on `Template`, `Variable` and `Job`. CLI commands in `cli/jobs.py` / `cli/templates.py`; the window only calls the pipeline.

**Tech Stack:** Python ≥3.11, PySide6, pytest, pytest-qt, ruff.

**Spec:** `docs/superpowers/specs/2026-12-16-content-grouping-design.md`

## Global Constraints

- No hardcoded domain values (field names, label texts, company suffixes) anywhere in code or defaults.
- UI text, CLI help and messages: Turkish. Code, comments, docs: English.
- `pipeline/` never imports Qt or `evrakci.ui`.
- Template file stays `version: 1`, job file stays `version: 2`; new fields additive, old files load unchanged, and files without the feature are written byte-identical to before (omit empty new fields).
- Commits: no `Co-Authored-By: Claude`, no `Claude-Session:` lines. Stage only files you touched (the tree holds unrelated uncommitted work in `docs/ideas/suite/` and `.impeccable/`).
- Run tests with `.venv/bin/pytest -q -p no:randomly -n 4 <paths>`; `.venv/bin/ruff check <changed files>` must be clean. 43 tests fail before this work because of font paths (`FontNotFound`); they are not ours to fix.

## Review Focus

1. A run whose key is unreadable on its first page (attachment first): no crash, no cut, values voted from the later pages.
2. A plan file edited by hand into an invalid shape (gap, overlap, unknown page, wrong job): refused with one Turkish sentence, job unchanged.
3. Re-running `plan-olustur` after an interrupted run: pages already read are not read again.
4. Turkish case in comparisons: `istanbul` vs `İSTANBUL`, `ı`/`I`, equal after normalising.
5. Removing a value cut in Kontrol, then undo: the mark comes back as it was.

## Safer defaults (owner to confirm)

Where the request left a choice open, the safer option was taken. The full rationale is in spec §12; each line is binding for the tasks below.

1. A key that differs while another key agrees **cuts** and is flagged `karisik`: a wrong split is easier to undo than two firms merged.
2. Benzerlik payı (tolerance) defaults to 1 character: a 1-character difference is treated as a misread, so no cut is made, but the page is flagged `benzer`. Range 0–5, per template.
3. `plan-uygula` refuses a plan if the job changed since `plan-olustur`, if the template id or revision differs, or if an "her N sayfa" filter covers the plan's pages.
4. CLI `--klasor` reads the top folder only. The window's "Klasör ekle" stays recursive, as before. `--sirala` defaults to `olusturma` (creation time; modification time on Linux), with natural name order on ties. PDF arguments together with `--klasor` are refused.
5. A page with no readable key stays in the current run (flagged `okunamadi`).
6. Vote ties are flagged for review, never decided silently. An empty comparison key never wins a vote.
7. Staff marks win over the machine: `elle` is always a boundary, `kaldirildi` never cuts, machine marks are recomputed.
8. A range that begins inside a document gets an uncertain machine cut (`aralik`). The recommended workflow is to read in chunks, then make one final plan over the whole job.
9. A page that fails to read is recorded and skipped, and the next run retries it.
10. Page readings are machine data: undo steps leave them out and undo/redo keep them. Rotating a page drops its reading.
11. In a plan file, only a typed value change counts as a staff correction. A voted value whose vote changed by apply time waits, flagged.
12. `plan-olustur` refuses, before reading anything, a template with no grouping key, a missing `--cikti` folder, or a range under an "her N sayfa" filter.
13. No existing keyboard shortcut changes: "Değere göre böl…" gets no access key.

---

### Task 1: Template grouping settings

**Files:** Modify `src/evrakci/pipeline/templates/model.py`, `src/evrakci/cli/templates.py`. Test `tests/test_template_grouping.py`.

**Produces:**
- `Variable.group_key: bool = False`
- `Template.equivalents: list[tuple[str, str]]` (default empty), `Template.group_tolerance: int = 1`
- `Template.set_group_key(name: str, on: bool)`, `Template.add_equivalent(find: str, replace: str)` (find NFC-trimmed, not empty, no duplicates by Turkish casefold → `TemplateError`), `Template.remove_equivalent(index: int)`, `Template.set_group_tolerance(value: int)` (0–5 else `TemplateError`)
- `Template.group_keys() -> list[Variable]`
- to/from dict: write `group_key` only when True, `equivalents` / `group_tolerance` only when not default; read them with validation (bad types → `TemplateError("Şablon dosyası bozuk: …")`). `template_revision` unchanged.
- CLI: `evrakci sablon anahtar SABLON DEGISKEN {acik,kapali}`, `sablon esdeger SABLON ekle BUL DEGISTIR`, `sablon esdeger SABLON kaldir SIRA` (1-based), `sablon esdeger SABLON listele`, `sablon benzerlik SABLON N`. Follow the existing `sablon` subcommand style.

- [ ] Tests: round-trip with all settings; old dict without the fields loads with defaults; dict of a template without settings has no new keys (byte-identical); `add_equivalent("", "x")` raises; duplicate find (`ltd` vs `LTD`) raises; tolerance 6 raises; `template_revision` equal before/after `set_group_key`; CLI commands change the stored template (use the existing CLI test helpers in `tests/test_cli_templates*.py`).
- [ ] Run, fail; implement; run, pass; ruff; commit `feat(templates): grouping keys, equivalents and tolerance`.

### Task 2: Job fields and value cuts

**Files:** Modify `src/evrakci/pipeline/job.py`, `src/evrakci/pipeline/cuts.py`. Test `tests/test_group_marks.py`.

**Produces:**
- `@dataclass(frozen=True) class GroupMark: reason: str; detail: str = ""; cut: bool = False`
- `UNCERTAIN_REASONS = ("karisik", "benzer", "tek_sayfa", "okunamadi")` in `job.py`
- `Job.page_values: dict[str, dict[str, VariableValue]]`, `Job.page_value_sources: dict[str, tuple[str, str]]` (template id, revision), `Job.group_marks: dict[str, GroupMark]`; serialised only when non-empty (reuse `_value_to_dict`).
- `Job.set_group_marks(page_ids: Iterable[str], marks: Mapping[str, GroupMark])`: drop existing marks on `page_ids`, then set `marks`.
- `add_cut(pid)`: on a page with a mark whose `cut` is False → `GroupMark("elle", mark.detail, True)`; `remove_cut(pid)`: a mark with `cut=True` → `GroupMark("kaldirildi", mark.detail, False)`. Manual/QR behaviour unchanged.
- `_split`: a mark with `cut=True` cuts before its page like a manual cut, kind `"deger"` (also on a left-out page: same pending rule as manual cuts). `cut_kinds` docstring lists `"deger"`.
- `job_state` includes `group_marks` (they are edits); `page_values` are not.

- [ ] Tests: `_split` cuts at a mark, kind `deger`; mark with `cut=False` does not cut; remove_cut → `kaldirildi`, add_cut again cuts; a manual cut and a mark on one page give one cut; round-trip `job_to_dict`/`job_from_dict` with all three fields; a job without them serialises without the keys; `job_state` changes when a mark changes, not when `page_values` change.
- [ ] Run, fail; implement; pass; ruff; commit `feat(job): page values and value cuts`.

### Task 3: `pipeline/runs.py`: compare keys, reading, grouping, vote

**Files:** Create `src/evrakci/pipeline/runs.py`. Test `tests/test_runs.py`.

**Consumes:** Task 1 template settings, Task 2 job fields, `read_document`, `edit_ops` (`ocr/metrics.py`), `compute_documents`, `render_page`.

**Produces:**
- `compare_key(text: str, equivalents: Sequence[tuple[str, str]]) -> str`: NFC → Turkish upper (`i→İ`, `ı→I`, then `.upper()`) → replace each equivalent (find/replace Turkish-uppercased, longest find first) → keep only `str.isalnum()` chars.
- `distance(a: str, b: str) -> int`: edits from `edit_ops`.
- `read_pages(job, template, page_ids, page_image: Callable[[str], Image], engine, progress=None, should_stop=None) -> int` (pages read now): skips pages whose `page_value_sources[pid] == (template.id, template_revision(template))`; stores into `job.page_values` / `page_value_sources`; `progress(done, total)`; returns when `should_stop()` is True.
- `@dataclass(frozen=True) class Group: page_ids: tuple[str, ...]; start: str; marks: Mapping[str, GroupMark]`
- `propose_groups(job, template, page_ids: Sequence[str]) -> list[Group]`: implements spec §5 over `page_ids` (job order, non-deleted, non-separator pages that are in documents), with existing document starts inside the range as hard boundaries (`start` = that document's `cut_kinds` kind). Keys from `page_values` via `compare_key`, `None` when flagged/empty. Marks: `degisti`/`karisik` with `cut=True` on the first page of a new group; `benzer`/`tek_sayfa`/`okunamadi` with `cut=False`. Detail text `"<Var adı>: <old> / <new>"`.
- `@dataclass(frozen=True) class Vote: value: VariableValue; support: int; of: int`
- `vote(template, page_values: Sequence[Mapping[str, VariableValue]]) -> dict[str, Vote]` per spec §6 (`of` = pages with any text for the variable).

- [ ] Tests (pure, build `Job`/`Template` objects and set `page_values` directly; no OCR):
  `compare_key("Örnek Ltd. Şti.", [])=="ÖRNEKLTDŞTİ"`; `compare_key("istanbul", [])==compare_key("İSTANBUL", [])`; equivalent `("LİMİTED ŞİRKETİ","LTD. ŞTİ.")` makes `"X Limited Şirketi"` equal `"X LTD ŞTİ"`; label equivalent `("VERGİ NO:", "")`.
  Grouping: `AAABBB` → 2 groups, second start `degisti`; `AAA?BB` (`?` unreadable) → `?` stays in first group, mark `okunamadi`; `AAABAA` → 1 group with `tek_sayfa` on the B page; `A A A A'` with A' one char off → 1 group, `benzer`; two keys, one equal one changed → cut `karisik`; a QR document boundary inside the range is kept as a boundary with its kind; first page unreadable → no cut, no crash (Review Focus 1).
  Vote: `[123, 123, 128]` → `123`, support 2 of 3, not flagged; tie `[1, 2]` → flagged; all flagged with text → flagged, suggestion = best text; raw text chosen is the most frequent spelling.
  `read_pages` with a fake engine (see `tests/` for existing fake engines, e.g. in `tests/test_template_read.py`): second call reads 0 pages (Review Focus 3); `should_stop` stops early.
- [ ] Run, fail; implement; pass; ruff; commit `feat(pipeline): content grouping core`.

### Task 4: `pipeline/plan.py`: plan file

**Files:** Create `src/evrakci/pipeline/plan.py`. Test `tests/test_plan.py`.

**Consumes:** Task 3. **Produces:**
- `class PlanError(Exception)` (Turkish message).
- `build_plan(job, template, page_ids: Sequence[str], batch_names: Mapping[str, str]) -> dict` (the JSON object of spec §7; names via `naming.build_name(template.filename_pattern, values_by_name, required)` with voted values; `None` → `""`). `job_state` from `pipeline.job.job_state(job)`.
- `write_plan(plan: dict, path: Path)` (UTF-8, `ensure_ascii=False`, indent 1, temp file + replace) / `read_plan(path) -> dict` (format/version check → `PlanError`).
- `@dataclass ApplyResult: documents: int; uncertain: int; edited_values: int`
- `apply_plan(job, template, plan: dict) -> ApplyResult`: all checks of spec §7 **before** any change (Review Focus 2); then `apply_template`, `set_group_marks` (cut marks from each group's `start` when it is `degisti`/`karisik`; a group whose start is a page with no mark but follows another plan group in the same existing document → `GroupMark("elle", "", True)` (hand-edited plan)), then for every computed document equal to a plan group `store_reading` with the voted values (`edited=True` when `value != voted`).
- `summary_text(plan) -> str`: `"412 belge, 9 belirsiz kesim"`.

- [ ] Tests: build → write → read → apply gives `compute_documents` equal to the plan groups and values in `current_values`; a hand-moved boundary is honoured; edited value stored `edited=True` and wins over `store_reading` later; each refusal (wrong format, other job id, changed `job_state`, gap, overlap, unknown page, page order, every-N filter on the pages) raises `PlanError` and leaves `job_to_dict(job)` unchanged.
- [ ] Run, fail; implement; pass; ruff; commit `feat(pipeline): plan file build and apply`.

### Task 5: Uncertain cuts in checks and selection

**Files:** Modify `src/evrakci/pipeline/export.py`, `src/evrakci/pipeline/select.py`. Test `tests/test_select_kesim.py`.

**Produces:** export check `"belirsiz kesim"` (document has a page with an uncertain mark) added to `GUVEN_CHECKS` and `GUVEN_DEFAULT`; select kind `kesim` (param `reasons`: list subset of `UNCERTAIN_REASONS`, default all) → pages with those marks, `reasons` counts per reason; docstring of `select.py` updated.

- [ ] Tests: a document with a `benzer` mark has the check and is matched by `guven` default; `kesim` matches only marked pages, filtered by `reasons`; `kaldirildi` marks are not uncertain.
- [ ] Commit `feat(select): uncertain cuts in checks and selection`.

### Task 6: CLI: folder input, plan commands, `sec kesim`

**Files:** Create `src/evrakci/pipeline/inputs.py`; modify `src/evrakci/cli/jobs.py`. Tests `tests/test_inputs.py`, `tests/test_cli_plan.py`.

**Produces:**
- `sorted_pdfs(folder: Path, order: str = "olusturma") -> list[Path]` (`ORDERS = ("olusturma", "degistirme", "ad")`; `*.pdf` case-insensitive, top folder only; birthtime → mtime fallback; natural-name tie-break; empty folder → `[]`).
- `is olustur AD [PDF ...] [--klasor DIR] [--sirala ORDER]` (PDFs or folder, at least one); `is ekle ID [PDF] [--klasor DIR] [--sirala]` (folder adds each file as a batch, one save at the end).
- `is plan-olustur ID --sablon SABLON [--sayfalar A-B] --cikti plan.json`: reads with `read_pages` (progress line like `oku`, saves every 25 pages and on stop), builds, writes, prints `summary_text`. Uses `default_engine()`; unavailable engine → `UserError`.
- `is plan-uygula ID plan.json`: loads the plan's template from the store, `apply_plan`, save, print result. `PlanError` → exit 2 with its message (add to `main.py`'s caught errors).
- `is sec kesim [--neden ...]` through the existing `sec` machinery.

- [ ] Tests: `sorted_pdfs` orders by mtime with `os.utime` (birthtime absent on Linux), natural names on equal times, `ad` order; `olustur --klasor` with three generated one-page PDFs (reuse the PDF fixtures/helpers in `tests/conftest.py`) makes three batches in order; `plan-olustur` with a fake engine monkeypatched over `default_engine` writes a valid plan; `plan-uygula` applies it and `is goster --json` shows the documents; a stale plan exits 2 with the Turkish message.
- [ ] Commit `feat(cli): folder input and plan commands`.

### Task 7: Window

**Files (expected; follow the screens' existing patterns):** `ui/sablon_inspector.py` (group key check box per variable, equivalents list, tolerance), `ui/kontrol_actions.py` / `ui/kontrol_dialogs.py` / `ui/actions.py` ("Değere göre böl…" action + dialog), `ui/timeline.py` / `ui/kontrol_paint.py` (draw `deger` cuts like manual; uncertain marks in the Kontrol colour), the "Ölçüte göre seç…" dialog (`kesim` kind), `ui/degerler_side.py` (vote line), `ui/yukle.py` ("Klasör ekle" + sort). Tests under `tests/ui/`.

**Consumes:** Tasks 1–6 only through their public functions; the dialog runs `read_pages` → `propose_groups`/`build_plan` → `apply_plan` in `workers.Task` with progress and cancel, and applies through `JobController` as one undo step named `"Değere göre bölündü"`.

- [ ] Tests (pytest-qt, like the existing `tests/ui` tests): check box changes the template's `group_key`; the dialog with a fake engine applies and the documents change, undo restores (Review Focus 5); `kesim` appears in the criteria dialog; folder add with sort adds batches in order.
- [ ] Screenshot of Kontrol with a value cut and an uncertain mark, and of the dialog, into `docs/screenshots/content-grouping/`.
- [ ] Commit `feat(ui): content grouping in Şablonlar, Kontrol, Değerler and Yükle`.

### Task 8: Docs and final check

- [ ] README.md / README.tr.md: a short "Değere göre bölme" section with the two commands.
- [ ] Full suite `-n 4`: only the 43 known font failures; `ruff check` reports no error in files this branch touched.
- [ ] Whole-branch review; fix; commit `docs: content grouping`.
