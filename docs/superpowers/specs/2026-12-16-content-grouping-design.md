# Evrakçı: content-based grouping ("Değere göre böl"). Design

**Status:** written 2026-12-16 for an overnight build. The owner was asleep, so every choice they had not
made is marked **[default]** with the safer option taken. Each one can be changed later.
**Owner decisions (2026-12-16):** build on today's layout (no `app/` restructure). No hardcoded values:
VKN, Ünvan, İşyeri adresi, Ticaret Sicil No and owner identity are the user's own template variables,
and the user marks which ones are grouping keys.

## 1. The job

Input: thousands of scanned pages, **one page per PDF**, in creation order. A document is **one unbroken run of
files**. The work is finding where each run starts and ends from what the pages say, naming each run
`<Ticaret Sicil No> - <Ünvan>` (the template's own file-name pattern), merging the run into one PDF and exporting.

- **Signals:** only the values read from the pages (and the cuts that exist already: QR pages, manual cuts).
- **Not signals:** blank pages, page size, expected page count.
- **OCR mistakes:** inside a group, the most common value of each field wins (a vote).

## 2. What exists and is reused

| Need | Already there |
|---|---|
| Reading a box with OCR | `templates/read.py:read_document` (run on each page as a one-page document) |
| Values with confidence, staff corrections win | `templates/values.py`, `review.py:store_reading` |
| Cuts, documents | `cuts.py:_split`, `Job.manual_cuts` |
| Names from a pattern, Windows-safe, unique | `naming.py`, `export.py:plan_export` |
| Merging pages from many PDFs into one, export, index.xlsx | `writer.py`, `exporting.py:export_job` |
| "Needs a look" reasons, selection by criterion | `export.py` checks → `select.py` `guven` |

Nothing above changes behaviour for jobs that do not use the feature.

## 3. Template settings (no values in code)

All grouping knowledge lives in the template, set by the user:

- **`Variable.group_key: bool`** ("Gruplama anahtarı"). A page whose key value differs from the current group
  starts a new document. Typical choice: Ticaret Sicil No and VKN. Ünvan is usually *not* a key, so an
  eski/yeni ünvan change inside one file does not cut; it is only voted.
- **`Template.equivalents: list[(find, replace)]`** ("Eşdeğer ifadeler"). Applied before two values are compared,
  never to the stored value. Covers shortenings (`LİMİTED ŞİRKETİ` → `LTD. ŞTİ.`), suffix variants, and label
  text caught in a box (`VERGİ NO:` → empty). Matching ignores case the Turkish way.
- **`Template.group_tolerance: int`** ("Benzerlik payı", default **1** [default]). Two key values that differ by at most
  this many characters (after normalising) are treated as "probably the same, misread": no cut, flagged.
- Label variants in different places on the page are covered by what exists: a variable has several boxes
  (sections), tried in order.

Generic comparison normalisation (code, but no domain values): NFC, Turkish upper case (i→İ, ı→I), equivalents,
then only letters and digits kept (spaces, dots, dashes dropped). This is the **comparison key**.

The fields are additive in the template file; `TEMPLATE_FORMAT_VERSION` stays 1, and an older Evrakçı that loads
the file ignores them. `template_revision` does not include them (they do not change what is read).

## 4. Per-page reading

`runs.read_pages` reads every page of the range as a one-page document with the template (`page` 1 and -1 both
mean that page; a section on page 2+ gives the existing NO_PAGE reading). Results go to
**`Job.page_values[pid]`** with **`Job.page_value_sources[pid] = (template_id, revision)`** (additive job fields,
format stays 2). A page already read with the same template and revision is skipped, so a stopped run resumes;
the CLI saves every 25 pages. Rotating a page (`Job.rotate`) drops its page reading and source, so the next grouping read
reads the turned page again.

A page that cannot be read (its file, the PDF or the engine fails on it) does not stop the run: it is stored with
every variable flagged and empty (the error on a `SectionReading(problem=…)` where the variable has a box) and
**no** source, so the next run tries it again. `read_pages` returns `ReadResult(read, failed)` (page id → Turkish
message); `plan-olustur` prints `N sayfa okunamadı: sayfa …` with each page's error, the window's dialog shows the
same line. Whether the engine is there at all is still checked once, before reading.

## 5. Grouping (`pipeline/runs.py`, pure, no imaging)

Input: the pages in job order, grouped by the documents the job already has (QR, manual and filter cuts are hard
boundaries; a group never crosses one), and each page's key values as comparison keys (`None` when the reading is
flagged or empty).

Walk each existing document page by page, keeping a running count of each key's comparison keys in the current
group. For page *p*, compare each readable key with the group's leading value for that key:

| Result for p | Decision | Mark on p |
|---|---|---|
| No key readable, or group has no values yet | stay | none (`okunamadi` mark if no key readable and p is not the first page) |
| Every readable key equal | stay | none |
| Some key differs by more than the tolerance, no key equal | **cut** | `degisti` (certain) |
| Some key differs, another key equal | **cut** [default: cutting is safer than merging two firms' papers] | `karisik` (uncertain) |
| Differences all within tolerance | stay | `benzer` (uncertain) |

Then one cleanup pass: a group of **one page** whose neighbours on both sides have the same leading keys is folded
back (no cut) and marked `tek_sayfa` (uncertain): one misread page in a run.

A range that begins inside an existing document (a `--sayfalar` chunk, a selection) starts its first group with
**`aralik`** (range edge, uncertain): the plan cuts there without knowing the pages before it. Applied, it is a
machine cut `GroupMark("aralik", "Aralık burada başlıyor", cut=True)`, never a staff `elle` cut, so a later plan over
more pages recomputes it. Read a large job in chunks, then make one final plan over the whole job (the readings are
kept, so that pass reads nothing again).

**Uncertain** = `karisik`, `benzer`, `tek_sayfa`, `okunamadi`, `aralik`. Uncertain marks never stop anything; they
make the document "Kontrol" (§8).

## 6. Vote

For each group and every template variable (keys and non-keys): count the comparison keys of the pages' unflagged
readings. The winner is the most common; its shown text is the most frequent raw text with that key (highest
confidence on a tie). The value is stored as a `VariableValue`:
- `value` = winner text, `confidence` = mean confidence of the agreeing pages;
- `flagged` when nothing unflagged was read (suggestion = best flagged text), or there is a tie for first place;
- `readings` = one `SectionReading` per distinct candidate (text, best confidence), so Değerler can show the others.

A variable no page has any text for is left out of the vote; when the plan is applied it is stored as read but
unreadable (`VariableValue("", 0.0, None, flagged=True)`, as `read_document` stores it), so the document counts as
read and a later "Yalnızca eksikleri oku" does not overwrite the voted values.

Vote support (`3/4 sayfa`) is kept in the plan file and on the group.

## 7. Plan file, two commands

```
evrakci is plan-olustur <iş> --sablon <şablon> [--sayfalar 1-500] --cikti plan.json
evrakci is plan-uygula  <iş> plan.json
evrakci is disa-aktar   <iş> --cikti KLASÖR        (unchanged)
```

`plan.json` (UTF-8, `format: "evrakci-plan"`, `version: 1`):

```json
{
  "format": "evrakci-plan", "version": 1,
  "job_id": "…", "job_state": "…", "created": "2026-12-16T23:10:00",
  "template": {"id": "…", "name": "…", "revision": "…"},
  "variables": {"<key>": {"name": "Ticaret_Sicil_No", "group_key": true}},
  "pages": [{"page": "b12/0", "position": 12, "file": "tarama_0012.pdf",
             "values": {"<key>": {"text": "123456", "confidence": 0.93, "flagged": false}}}],
  "groups": [{"number": 1, "pages": ["b1/0", "b2/0"], "start": "start|qr|manual|filter|degisti|karisik|aralik",
              "marks": [{"page": "b2/0", "reason": "benzer", "detail": "Ticaret_Sicil_No: 123456 / 123458"}],
              "values": {"<key>": {"value": "123456", "voted": "123456", "support": 2, "of": 2, "flagged": false}},
              "name": "123456 - ÖRNEK LTD. ŞTİ."}]
}
```

- **`plan-olustur`** reads missing page values, groups, votes, writes the file, prints a summary
  (`412 belge, 9 belirsiz kesim`). It changes nothing in the job except the page values it read.
  Before reading anything it refuses (one Turkish sentence) a template with no grouping key, a range that an
  "her N sayfa" filter covers any page of, and a `--cikti` whose folder does not exist: what `plan-uygula` or the
  write would refuse later is refused before hours of reading.
- **The file may be edited by hand** before applying: move pages between neighbouring groups (cuts), change a
  `value`. A `value` that differs from `voted` is stored as a staff correction (`edited`, wins over later reads).
  A `value` equal to `voted` stores the vote recomputed when the plan is applied; if that vote no longer shows the
  same text (pages moved by hand, a tie now), the value is stored **flagged** with `voted` as its suggestion, not as
  a staff correction.
- **`plan-uygula`** checks: format/version, the job id, `job_state` unchanged since the plan was made [default:
  refuse and ask to rebuild rather than guess], groups contiguous and in job order, covering exactly the plan's
  pages; no "her N sayfa" filter on those pages [default: refuse, ask to remove it first]. Then it applies the
  template to the pages, writes the cuts as **`Job.group_marks`**, and stores the voted values on the documents.
  Every refusal is one Turkish sentence.
- `job_state` gains nothing new: page values are not edits. Nor are they in the window's undo steps
  (`job.edit_snapshot`): undo and redo keep the page readings as they are (as they keep page sizes), so an undo
  past a read never drops hours of reading, and a step stays small. The saved job file still holds them.

`Job.group_marks: dict[pid, GroupMark(reason, detail, cut: bool)]`, additive. `_split` cuts before a mark with
`cut=True` exactly like a manual cut, with kind **`"deger"`**. `Job.add_cut` / `remove_cut` treat a mark cut as a
cut: removing it sets `cut=False` and the reason to `kaldirildi` (staff decided; no longer uncertain). Applying a
new plan over pages replaces the marks on those pages.

## 8. Uncertain cuts in existing views

- `export.plan_export` gains the check **`belirsiz kesim`** for a document whose first page, or any page, has an
  uncertain mark. It joins `GUVEN_CHECKS`, so Dışa Aktar's pre-flight, index.xlsx "needs check", `is sec guven`
  and Kontrol's "Kontrol gerekenler" all show it with no extra code paths.
- New select kind **`kesim`** (params `reasons`, default all uncertain) → the pages carrying those marks:
  `is sec kesim`, and the same in Kontrol's "Ölçüte göre seç…" next to Güven.

## 9. Input: a folder of thousands of files

- `is olustur AD --klasor DIR [--sirala olusturma|degistirme|ad]` and `is ekle ID --klasor DIR …`: every `*.pdf`
  directly in the folder (not subfolders [default]). Avoids Windows' ~32,000-character command line.
- **Sort** default `olusturma` [default]: `st_birthtime` where the platform gives it (Windows; macOS), else the
  modification time (Linux has no creation time in `os.stat`; a scanner's files are not modified later). Ties and
  equal times: natural name order (`tarama_2` before `tarama_10`). `pipeline/inputs.py:sorted_pdfs`.
- The window's Yükle screen offers the same: "Klasör ekle" with the sort choice, through the same function; it also
  takes the PDFs in subfolders (`recursive=True`), the CLI's `--klasor` does not. The README says so.

## 10. Window (existing screens only, no new screen)

- **Şablonlar:** per variable "Gruplama anahtarı" check box; template settings get "Eşdeğer ifadeler" (a two-column
  list) and "Benzerlik payı".
- **Kontrol:** "Değere göre böl…" next to the "her N sayfa" filter action, on the selection (or the whole job with
  none selected). A dialog picks the template (default: the one on those pages), runs read → group → vote in a
  worker with progress and cancel, shows `N belge, M belirsiz kesim`, and **Uygula** applies it as one undo step.
  It calls `build_plan` / `apply_plan`, the same functions as the CLI. Value cuts are drawn like manual cuts;
  uncertain marks get the Kontrol colour on the timeline.
- **Ölçüte göre seç…:** the `kesim` kind ("Belirsiz kesimler").
- **Değerler:** voted values appear as normal values; the inspector shows the vote ("3/4 sayfa", the other
  readings).
- **Yükle:** "Klasör ekle" with sort (§9).

## 11. What moves out of `ui/`

Nothing has to move for this feature: every new rule lives in `pipeline/` (`runs.py`, `plan.py`, `inputs.py`,
`select.py`, `export.py`), and the window only calls it. The wider moves listed in the foundation design §9
(`degerler_model`, `disa_aktar_model`, the undo history, `kontrol_review`'s `incelendi.json`) stay for later; none
of them is needed for CLI parity here, because uncertain cuts reach Dışa Aktar through `plan_export`'s checks.

## 12. Defaults taken (confirmed by the owner, 2026-12-17)

1. A key that differs while another key agrees **cuts** (flagged), rather than merging.
2. Tolerance 1 character for "probably a misread".
3. A changed job refuses an old plan; a plan over an "her N sayfa" filter is refused.
4. Folder input reads the top folder only; sort by creation time, falling back to modification time on Linux.
5. Pages with no readable key stay in the current run (an attachment page with no header belongs to the run).
6. Vote ties are flagged for review, never decided silently.
7. A plan whose range begins inside a document cuts there as an uncertain machine cut (`aralik`, "Aralık sınırı"),
   not a staff cut; a later plan over the whole job recomputes it.
8. A page that fails to read is stored unreadable and retried by the next run; the run goes on.
9. A plan value left as voted, whose vote changed by apply time, waits flagged (suggestion = the planned text);
   only a typed change is a staff correction.
10. Page readings are machine data: undo steps leave them out and undo/redo keep them (the job file keeps them).
11. Rotating a page drops its page reading; the next grouping read reads it again.
12. `plan-olustur` refuses a template without a grouping key, a range under an "her N sayfa" filter and a missing
    output folder before it reads anything.
