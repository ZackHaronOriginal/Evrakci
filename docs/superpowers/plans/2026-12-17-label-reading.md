# Label-anchored reading and firm linking Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Read fields by their label wherever they sit on the page, check value shapes, clean suffixes, keep
sensitive areas out of the exported text layer, and cut documents by firm (linked Sicil/VKN/ünvan) along the
creation order.

**Architecture:** Reading changes stay inside `pipeline/templates/` (a section turns a page into text; everything
downstream sees `VariableValue`s as today). Firm linking replaces the key-change walk inside `pipeline/runs.py`;
marks, vote, plan file, naming and export keep their interfaces. The window gets options in the existing Şablonlar
screen and its "Gruplama…" dialog only.

**Tech Stack:** Python ≥ 3.11, PySide6, Tesseract via the existing `OcrEngine` (`read_page` words with boxes,
`read_region`), OCRmyPDF + pikepdf for the export text layer, pytest + pytest-qt, ruff.

**Spec:** `docs/superpowers/specs/2026-12-17-label-reading-design.md` (builds on
`docs/superpowers/specs/2026-12-16-content-grouping-design.md`). All defaults in both are confirmed by the owner.

## Global Constraints

- No hardcoded field values: no field names, label words, place names or suffixes in code. Labels, shapes, suffixes,
  roles and ranges live in user templates and the shared label lists file. Only OCR properties (confusable character
  pairs, the leading `:`/`-`/`.` trim) may be in code.
- Creation order is never changed by grouping; a document is always an unbroken run in that order. Time alone never
  cuts.
- Backend in `src/evrakci/pipeline/` imports nothing from `evrakci.ui`; every feature is usable from the CLI.
- Window: options inside Şablonlar (section editor, variable inspector) and the existing "Gruplama…" dialog. No new
  screen or tab. No existing access key moves (shortcut audit stays green).
- Staff-facing messages are one Turkish sentence; CLI errors exit 2, as the other `sablon` commands.
- A template that uses any label section is saved as `TEMPLATE_FORMAT_VERSION = 2`; one without stays version 1
  and byte-identical to today.
- `template_revision` includes: anchors (labels, resolved shared-list contents, range, strip, gap), sensitive flag
  is excluded (it changes export, not reading), suffix lists and per-variable suffix flags. It excludes shapes and
  roles.
- No coloured-ink filter in this build (`ink` is not added). Stamped values are flagged by the existing rules.
- Tests use synthetic pages only (`samples/synthetic/`, `evrakci.pipeline.ocr.synthetic`); never real member data.
- Test command: `.venv/bin/pytest -q -p no:randomly -n 4 <paths>`; full suite must stay at 0 failed / 0 errors.
  `ruff check` clean on every changed file.
- Commits: local only on `feat/content-grouping`, no push, no Claude co-author or session lines.

## Review Focus

1. A label that appears twice on a page (a footer sentence repeating "ticaret ünvanı"): the top-most match in the
   search area wins, the reading is flagged and its confidence lowered — never the footer silently.
2. A firm whose pages are interrupted by a page with no key, a name only, or a misread key: one document, no cut
   (sandwich rule). A *trusted* other key in between: cuts around it, both flagged `karisik`, order unchanged.
3. One misread Sicil No on one page must not merge two firms: confidence + shape gate, one-key-per-firm refusal,
   single-bridge hold-back.
4. Old templates and jobs: a version-1 template loads and reads exactly as today; a job grouped before this change
   keeps its staff marks; a version-2 template is refused by the old loader with the Turkish message.
5. A sensitive area whose label is not found on a page: export lists it in the checks ("Hassas alan bulunamadı"),
   never exports silently with the text in the layer.

---

### Task 1: Value shapes

**Files:**
- Create: `src/evrakci/pipeline/templates/shapes.py`
- Modify: `src/evrakci/pipeline/templates/model.py` (`Variable.shapes`, set/add/remove, (de)serialise only when
  non-empty), `src/evrakci/pipeline/templates/read.py` (flag, next section, suggestion)
- Test: `tests/test_template_shapes.py`, `tests/test_template_read.py`

**Interfaces:**
- Produces: `compile_shape(mask: str) -> re.Pattern` (raises `TemplateError` on an empty or invalid mask),
  `matches(value: str, shapes: Sequence[str]) -> bool`, `shape_suggestion(value: str, shapes) -> str | None`;
  `Variable.shapes: list[str]`; `Template.add_shape(var_name, mask)`, `remove_shape(var_name, index)`.

- [ ] Write failing tests: `###`, `####`, `@+/#+` accept `"123"`, `"1234"`, `"Gemlik/300"`, `"Orhangazi/3000"`,
  `" 123 "`; reject `"12"`, `"12345"`, `"Gemlik/"`; `@` accepts `ç ğ ı İ ö ş ü`; `shape_suggestion("12O4", ["####"])
  == "1204"`; `shape_suggestion("Gem1ik/300", ["@+/#+"])` is `None` only if two substitutions are needed (here one:
  `1→l`, so `"Gemlik/300"`); a reading failing all shapes is flagged with problem `"Biçime uymuyor: ###, ####"` and
  the next section is tried; empty `shapes` changes nothing (existing read tests unchanged).
- [ ] Run, see them fail; implement; run `tests/test_template_shapes.py tests/test_template_read.py
  tests/test_template_model.py`; pass.
- [ ] Commit `feat: value shapes for template variables`.

### Task 2: Suffix removal in stored values

**Files:**
- Modify: `templates/model.py` (`Template.strip_suffixes: list[str]`, `Variable.strip_suffixes: bool`, add/remove,
  `template_revision`), `templates/read.py` (apply after a reading is chosen; raw text stays in
  `SectionReading.text`)
- Test: `tests/test_template_suffixes.py`

**Interfaces:**
- Produces: `strip_suffix(value: str, suffixes: Sequence[str]) -> str` in `templates/values.py` (end of value only,
  Turkish case ignored, surrounding spaces/punctuation ignored, longest first, once).

- [ ] Failing tests: `"Gemlik Tekstil ŞUBESİ"` with `["şubesi"]` → `"Gemlik Tekstil"`; a suffix in the middle is
  kept; only opted-in variables change; `template_revision` changes when the list or a flag changes; naming uses the
  cleaned value (`naming.py` test through `read_document`).
- [ ] Implement; run the touched test files plus `tests/test_naming*.py`; commit `feat: remove listed suffixes
  from stored values`.

### Task 3: Locating a label and its value range

**Files:**
- Create: `src/evrakci/pipeline/templates/locate.py`
- Modify: `templates/model.py` (`Anchor` dataclass; `Section.anchor: Anchor | None`; `Section.sensitive: bool`;
  format version 2 only when an anchor exists; strict loader accepts version 2)
- Test: `tests/test_template_locate.py`, `tests/test_template_model.py`

**Interfaces:**
- Produces: `Anchor(labels: list[str], shared: str | None, range_mm: tuple[float, float, float, float],
  strip: bool = False, gap_mm: float = 8.0)`; `QUICK_RIGHT`, `QUICK_BELOW` helpers returning `range_mm` for a label
  box; `text_lines(words: list[Word]) -> list[Line]`; `find_label(lines, variants, search_px) ->
  LabelMatch | None` (`box`, `edits`, `count`); `value_region(match, anchor, page_size, dpi) -> Box | None`;
  `strip_region(gray: Image, match, region, gap_px) -> Box`.

- [ ] Failing tests on synthetic word lists (no OCR): reading order across all variants beats longest-first (footer
  case from the trial); `"UNVANI"`/`"Ünvanı:"` match `"Ünvanı"`; a phrase two edits off a 6-letter label does not;
  `count > 1` when the label repeats; range is clipped to the page; the right-hand range stops at the first 8 mm blank
  gap (on a drawn image); strip height follows the measured line; `Anchor` round-trips; a template with an anchor is
  written as version 2 and a version-1 file is byte-identical to today; the loader refuses an unknown version with
  `"Bu şablon daha yeni bir Evrakçı ile yapılmış."`.
- [ ] Implement per spec §3.2 and §4.1; run; commit `feat: find a label and place its value range`.

### Task 4: Shared label lists

**Files:**
- Create: `src/evrakci/pipeline/templates/label_lists.py`
- Modify: `templates/store.py` (export embeds used lists; import merges with `merge: bool | None`),
  `templates/model.py` (`template_revision(template, lists)` resolves shared contents)
- Test: `tests/test_label_lists.py`, `tests/test_template_store.py`

**Interfaces:**
- Produces: `LabelList(name, kind, variants)`, `LabelListStore(root)` with `create`, `add`, `remove`, `delete`
  (refuses while used, naming the templates), `get`, `all`; file `etiket_listeleri.json` beside the templates,
  written atomically like the template store; `resolved_labels(anchor, store) -> list[str]` (own + shared,
  duplicates by comparison key dropped).

- [ ] Failing tests: union and de-duplication; deleting a used list is refused with the template names; adding a
  variant changes the revision of templates using it and of no other; export embeds a copy; import adds a missing
  list, and for a differing list asks (CLI flag) instead of overwriting.
- [ ] Implement; run; commit `feat: shared label lists`.

### Task 5: Reading label sections

**Files:**
- Modify: `templates/read.py` (`read_document` accepts `lists`; per-page word cache; anchor path; confidence
  `× (1 − 0.1 × edits)`, `× 0.9` when the label repeats; problem texts `"Etiket bulunamadı: …"`,
  `"Etiketin yanında yazı yok."`), `pipeline/runs.py: read_pages` (pass lists, share the cache per page),
  `pipeline/plan.py` (revision with lists)
- Test: `tests/test_template_read.py`, `tests/test_runs.py`

**Interfaces:**
- Consumes: Task 3 `find_label`, `value_region`, `strip_region`; Task 4 `resolved_labels`.
- Produces: `read_document(template, page_count, page_image, engine, lists=None)` (old call sites unchanged when
  `lists` is omitted).

- [ ] Failing tests with a fake engine returning fixed words and region texts: label section reads the region;
  page OCR runs once per page however many label sections; a box-only template never calls `read_page`; missing
  label falls through to the next section; with real Tesseract (`@needs_tesseract`), a synthetic page with
  "Şube Ünvanı:" at two different positions is read by one section.
- [ ] Implement; run the template and runs tests; commit `feat: read template sections by label`.

### Task 6: Firm linking along creation order

**Files:**
- Modify: `pipeline/runs.py` (replace the key-change walk in `propose_groups` with firm assignment; keep
  `_fold_single_pages` and staff marks), `templates/model.py` (`Variable.firm_name: bool`, "Firma adı"),
  `pipeline/job.py` (`UNCERTAIN_REASONS` + `tekrar`), `pipeline/plan.py` (`firm` number per document)
- Test: `tests/test_runs_firms.py`, `tests/test_plan.py`

**Interfaces:**
- Produces: `link_firms(pages: Sequence[PageKeys], tolerance, equivalents, min_confidence) -> FirmLinks`
  (union-find; `firm_of(page_id) -> int | None`, `conflicts: dict[page_id, str]`); `Group.firm: int | None`.

- [ ] Failing tests, page values given directly (no OCR):
  - Sicil + yeni ünvan on p1, yeni ünvan only on p2, Sicil only on p3 → one firm, one document.
  - Cover page with only firm B's ünvan between A's last page and B's first → joins B (neighbour rule).
  - A, (no key), (name only of A), (misread Sicil failing `####`), A → one document (sandwich).
  - A, trusted key of B, A → order kept, cuts around B, both flagged `karisik`.
  - A … B … A (A again after B's document) → third document flagged `tekrar`.
  - A page joining two groups each backed by ≥ 2 pages → not merged, flagged.
  - A group never holds two Sicil numbers: the second is refused and its page flagged.
  - Names alone never merge two keyed groups.
  - Staff `elle` and `kaldirildi` marks survive recomputation unchanged.
  - Same input twice → identical groups and marks.
  - Pages with equal timestamps keep their given order (grouping never reorders).
- [ ] Implement per spec §13.1; run `tests/test_runs*.py tests/test_plan.py tests/test_cli_plan.py`; commit
  `feat: cut documents by linked firm along creation order`.

### Task 7: Clearing a checked uncertain mark (I9)

**Files:**
- Modify: `pipeline/job.py` (staff reason `onaylandi`; machine recomputation keeps it), `pipeline/select.py`
  (`kesim` excludes `onaylandi`), `pipeline/export.py` (no "belirsiz kesim" for it), `ui/kontrol_*` (action
  "Kesimi onayla" in the existing context menu, no access key), `cli/jobs.py` (`is kesim-onayla ID SAYFA`)
- Test: `tests/test_cuts.py`, `tests/ui/test_kontrol_select.py`

- [ ] Failing tests: confirming a flagged cut keeps the cut and drops it from `kesim` selection and export checks;
  confirming a flagged non-cut mark clears the flag; undo restores the flag; a later plan does not bring it back.
- [ ] Implement; run; commit `feat: staff can confirm an uncertain cut`.

### Task 8: Sensitive areas left out of the text layer

**Files:**
- Modify: `pipeline/ocr/textlayer.py` (optional `blank: dict[int, list[Box]]` per page), `pipeline/exporting.py`
  (collect sensitive regions per output page; check `"Hassas alan bulunamadı"`), `pipeline/export.py` (check name)
- Test: `tests/test_textlayer.py`, `tests/test_export*.py`

**Interfaces:**
- Produces: `add_text_layer(src, dst, tessdata=None, pdfa=True, jobs=None, blank=None)`.

- [ ] **Spike first (timeboxed):** OCR a copy of the PDF whose sensitive rectangles are painted white, then graft
  that text layer onto the original pages with pikepdf (OCRmyPDF's own grafting is the model). Keep the spike only
  if `pdftotext` of the output contains no word from the blanked region and every other word is kept. If grafting
  fails, the fallback is: that page gets no text layer and the export check says so — never the full text.
- [ ] Failing tests: synthetic PDF with a value in a sensitive region → output text has no such word and keeps the
  rest; a page whose sensitive label was not found is listed in the checks; PDF/A still validates or falls back as
  today.
- [ ] Implement; run `tests/test_textlayer.py tests/test_export*.py`; commit `feat: keep sensitive areas out of
  the exported text layer`.

### Task 9: Creation time on Windows with Python 3.11

**Files:**
- Modify: `pipeline/inputs.py` (`when()`: `st_birthtime` if present, else `st_ctime` on Windows, else `st_mtime`)
- Test: `tests/test_inputs.py`

- [ ] Failing test: with a stat object lacking `st_birthtime` and `sys.platform == "win32"`, `st_ctime` orders the
  files; on other platforms `st_mtime` does, as today. Equal timestamps keep natural name order (existing test).
- [ ] Implement; run; commit `fix: use creation time on Windows when Python has no st_birthtime`.

### Task 10: CLI

**Files:**
- Modify: `src/evrakci/cli/templates.py`, `src/evrakci/cli/main.py` (new group `etiket-listesi`)
- Test: `tests/test_cli_templates.py`, `tests/test_cli_label_lists.py`

**Interfaces (Turkish, as spec §6 and §3.3):** `sablon etiket SABLON DEGISKEN BOLUM --etiket … [--ortak AD]
[--aralik X0 Y0 X1 Y1 | --sag | --alt] [--serit] [--bosluk MM] [--hassas]`, `--kaldir`; `sablon bicim SABLON
DEGISKEN ekle|kaldir|listele`; `sablon ek SABLON ekle|kaldir|listele` and `sablon ek SABLON DEGISKEN acik|kapali`;
`sablon firma-adi SABLON DEGISKEN acik|kapali`; `etiket-listesi olustur|ekle|kaldir|listele|sil`;
`sablon test` prints where each label was found and the region in mm; `sablon ice-aktar --birlestir|--atla`.

- [ ] Failing tests for each command's happy path, one refusal each (unknown section, range with `--serit` wholly
  below the label, deleting a used list), and `sablon goster` showing anchors, shapes, suffixes and roles.
- [ ] Implement; run; commit `feat: CLI for label reading, shapes, suffixes and label lists`.

### Task 11: Window (Şablonlar and Gruplama…)

**Files:**
- Modify: `ui/sablon_inspector.py`, `ui/sablon_canvas.py`, `ui/sablon_live.py`, `ui/sablon_grouping.py`
- Create: `ui/sablon_label_list_dialog.py` (small dialog opened by "Düzenle…", same pattern as "Gruplama…")
- Test: `tests/ui/test_sablon_labels.py`, `tests/ui/test_grouping_window.py`, shortcut audit

- [ ] Failing tests: "Etikete göre bul" switches the drawn box to "Arama alanı" and shows Etiketler, Ortak liste +
  Düzenle…, Okunacak aralık with Sağında/Altında, Yalnızca şerit oku + Boşluk, Hassas alan; "Dene" outlines the found
  label and draws the range; a missing label shows the problem text; "Biçimler" list with the hint; "Firma adı" check
  box next to "Gruplama anahtarı"; "Kaldırılacak ekler" in Gruplama… and "Ekleri kaldır" per variable; every change
  is one undo step; no new tab; shortcut audit count unchanged except new actions without access keys.
- [ ] Implement; run `tests/ui` for the touched files and the audit; commit `feat: label reading options in
  Şablonlar`.

### Task 12: Docs, screenshots, final check

- [ ] README.md / README.tr.md: "Etikete göre okuma", "Biçimler", "Ortak etiket listeleri", "Hassas alan", firm
  linking in "Değere göre bölme"; screenshots via `tools/screenshots.py` into `docs/screenshots/label-reading/`.
- [ ] Full suite with the test command: 0 failed, 0 errors. `ruff check` clean on changed files.
- [ ] Whole-branch review; fix; commit `docs: label reading`.
