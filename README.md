# Evrakçı

**English** | [Türkçe](README.tr.md)

[![CI](https://github.com/ZackHaronOriginal/Evrakci/actions/workflows/ci.yml/badge.svg)](https://github.com/ZackHaronOriginal/Evrakci/actions/workflows/ci.yml)

**An open-source, all-round quality-of-life toolbox for paperwork at chambers of commerce.**
The first module, *Tara ve Ayır* (scan and split), turns a big scanned pile into split,
searchable PDFs, one per document, named from values read off the page. Documents never
leave the building.

Built for any chamber of commerce or commodity exchange, and configurable for anyone else:
the app decides nothing about what your documents contain.

## Status

🚧 Early development. Not ready for production use yet.

## How it works

```
Pile of paper ──► unstaple once ──► feed through the copier in batches ──► scanned PDFs
                                                                              │
   1. Job          combine the batches, in order  ◄──────────────────────────┘
   2. Split        QR separator pages + filters on selected pages ("every N pages")
   3. Timeline     see every page, fix cuts, rotate or delete pages
   4. OCR          Turkish text layer, searchable PDFs
   5. Templates    your own variables, e.g. {Firma_Unvani}, drawn on example documents
   6. Review       check and fix the values read
   7. Export       one PDF per document, named from your variables, plus an Excel index
```

Every step works from the command line (see below) and in the window (`evrakci-arayuz`).
Design: [docs/superpowers/specs/2026-11-06-scan-and-split-design.md](docs/superpowers/specs/2026-11-06-scan-and-split-design.md)

## The window

Six tabs in the title band (Ctrl+1 to Ctrl+6), the same core as the command line. Ctrl+K opens the
command palette, Shift+F1 lists every shortcut, and Ctrl+, opens the settings (light, dark and
high-contrast themes, text size 100 to 150 %, density). Screens shown with invented example data
only (light theme, 1366x768).

| | |
|---|---|
| ![Yükle](docs/screenshots/yukle.png) | ![Kontrol](docs/screenshots/kontrol.png) |
| ![Şablonlar](docs/screenshots/sablonlar.png) | ![Değerler](docs/screenshots/degerler.png) |
| ![Dışa Aktar](docs/screenshots/disa-aktar.png) | ![Rehber](docs/screenshots/rehber.png) |

## Principles

- **Local-first.** A desktop app (Windows first, Linux and macOS too) running on the chamber's own computers. No cloud OCR, no uploads to third parties.
- **Human in the loop.** The software suggests and staff confirm. OCR will make mistakes, and the review screen is where they get caught.
- **Turkish-first.** The UI, command line and guide are in Turkish.
- **Configurable, not hardcoded.** Users create their own templates and variables. Nothing about
  any specific document is built into the code.
- **CLI first.** Everything works from the `evrakci` command line. The window is a second entry
  point over the same core.
- **Easy install.** A normal Windows installer for staff. No Python knowledge needed.

## Repository layout

```
src/evrakci/pipeline/   Core processing (no Qt): jobs, page analysis, cuts, writing PDFs
src/evrakci/cli/        The `evrakci` command line
src/evrakci/ui/         PySide6 (Qt) window (`evrakci-arayuz`)
tests/                  Automated tests (tests/ui for the window)
tools/                  Checks and helpers for the window (screenshots, measuring)
docs/                   Architecture, licensing, Turkish scanning guide
samples/synthetic/      SYNTHETIC test documents only (see below)
```

## ⚠️ Never commit real documents

This repository is public. **Do not commit real documents or anything containing
member data**, not even "just for testing". Use synthetic documents in `samples/synthetic/`.
Real scans belong in `data/`, which is git-ignored.

## Install (Windows)

The installer is built automatically by GitHub Actions ("Windows installer" workflow):
open the latest successful run and download the **Evrakci-Kurulum** artifact. It installs
the window (`evrakci-arayuz`), the command line (`evrakci`), Tesseract and the official
Turkish OCR data — nothing else to install. Job data stays in your user folder and is kept
when you uninstall. Licences of bundled components: `licenses\NOTICE.txt` in the install folder.

## Install (Linux)

The "Linux build" workflow builds `evrakci-<sürüm>-linux-x86_64.tar.gz` and its `.sha256`
(artifact **Evrakci-Linux**). It is built on Ubuntu 22.04 and tested on clean Debian 12 and
Ubuntu 24.04 systems, so it runs on Ubuntu 22.04 or newer, Debian 12 and Pardus 23. Tesseract
comes from the system; the Turkish OCR data (tur_best) is bundled. Most desktops already have
the window libraries; on a minimal system install them with:

```bash
sudo apt install tesseract-ocr libxcb-cursor0 libxcb-icccm4 libxcb-util1 libxcb-image0 \
  libxcb-keysyms1 libxcb-render-util0 libxcb-xkb1 libxcb-shape0 libxkbcommon-x11-0 libegl1 libgl1 libdbus-1-3
```

```bash
tar -xzf evrakci-0.0.2-linux-x86_64.tar.gz
```

```bash
./evrakci-0.0.2/kur.sh
```

`kur.sh` installs for the current user only (never with sudo), adds Evrakçı to the applications
menu and links `evrakci` and `evrakci-arayuz` into `~/.local/bin` (on Ubuntu, log out and in
once if that folder was new). It warns about any missing system library and prints the exact
uninstall command (normally `~/.local/share/evrakci-uygulama/kaldir.sh`); uninstalling keeps
jobs and templates. Close Evrakçı before installing a new version.

## Development

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
ruff check . && pytest
```

`evrakci` runs the command line. `evrakci-arayuz` opens the window.

### Quality checks

The window is checked by tools that run offscreen (no screen needed) with invented data only.
Set `QT_QPA_PLATFORM=offscreen` (on Windows: `$env:QT_QPA_PLATFORM = "offscreen"`).
CI runs the first four; see [docs/ui-goal/ci-gates.md](docs/ui-goal/ci-gates.md) for what it cannot run.

```bash
pytest -q                                                       # the whole suite
python .claude/skills/shortcut-audit/audit_shortcuts.py --check  # keys: conflicts, a test per key
python .claude/skills/shortcut-audit/audit_shortcuts.py --contract docs/ui-goal/shortcut-contract.tsv
python tools/ui_measure.py --out ui-measure.tsv --enforce        # sizes, contrast, focus ring vs rules.json
python .claude/skills/perf-profile/perf_kontrol.py --pages 1000  # Kontrol tab scroll and thumbnails
python tools/screenshots.py matrix shots                         # 6 tabs x 3 themes x 2 sizes x 2 text sizes
```

`ui_measure.py` reports every rule in `docs/ui-goal/rules.json` and fails only for rules marked
enforced. `perf_kontrol.py` has its own options and thresholds (`.claude/skills/perf-profile/SKILL.md`).
`screenshots.py matrix` also prints a clipping report. Shortcut map: `docs/ui-goal/shortcuts.md`.

### Command line (komut satırı)

```bash
evrakci ayirac ayirac.pdf --adet 10                 # print QR separator sheets
evrakci is olustur "Seçim 2026" tarama1.pdf tarama2.pdf   # prints the job id
evrakci is filtre <id> 1-40 2                       # pages 1-40: every 2 pages is a document
evrakci is kes <id> 57                              # extra cut before page 57
evrakci is kesim-onayla <id> 57                      # confirm the uncertain cut before page 57
evrakci is goster <id>                              # list the documents
evrakci is disa-aktar <id> --cikti cikti            # one PDF per document
```

Every exported PDF gets a searchable Turkish text layer and is saved as PDF/A-2b (no Ghostscript).
If a file fails the PDF/A check it is saved as a normal searchable PDF and the output says so.
`--metin-katmani-yok` skips the text layer. A single file: `evrakci ocr giris.pdf cikti.pdf`.
OCR uses Tesseract with the official `tur_best` data when installed (`evrakci ocr-modelleri-indir`).
See [docs/ocr-motor-karsilastirma.md](docs/ocr-motor-karsilastirma.md) for the engine comparison.

Page numbers always match the order of the scanned pile. `evrakci --help` and
`evrakci is --help` list every command.

### Templates (şablonlar)

A template is made by you: name your own variables, then mark where each one is on the page
(millimetres from the top-left). Add more boxes (variants) from other example documents of the
same kind; they are tried in order and the first confident reading wins.

```bash
evrakci sablon olustur "Seçim Yetki Belgesi"                      # prints the template id
evrakci sablon degisken-ekle <sablon> "Firma Ünvanı" --zorunlu
evrakci sablon bolum-ekle <sablon> "Firma Ünvanı" --sayfa 1 --kutu 20,40,150,50
evrakci sablon bolum-ekle <sablon> "Firma Ünvanı" --sayfa 1 --kutu 20,40,150,62 --ornek uzun.pdf
evrakci sablon dosya-adi <sablon> "{Firma Ünvanı}"
evrakci sablon test <sablon> ornek.pdf                            # see what each box reads
evrakci is sablon-uygula <id> 1-40 <sablon>
evrakci is oku <id>                                               # read every templated document
```

Templates can be shared between PCs with `sablon disa-aktar` / `sablon ice-aktar`.

### Reading by label, value shapes, shared label lists

A section can look for a **label** on the page and read the value next to it, so the value
need not be at the same spot on every document. Optional value **shapes** (`#` digit, `@` letter,
`+` one or more) flag readings that do not fit, and listed **suffixes** are removed from stored values.

```bash
evrakci etiket-listesi olustur "Ünvanlar" --tur Ünvan             # a list shared by templates
evrakci etiket-listesi ekle "Ünvanlar" "Şube ünvanı"
evrakci sablon etiket <sablon> "Firma Ünvanı" 1 --etiket "Ünvanı" --ortak "Ünvanlar" --sag
evrakci sablon etiket <sablon> "Firma Ünvanı" 1 --aralik 1 -1 80 5 --serit --hassas
evrakci sablon etiket <sablon> "Firma Ünvanı" 1 --kaldir          # back to a plain box
evrakci sablon bicim <sablon> "Sicil No" ekle "####"              # also: kaldir N, listele
evrakci sablon ek <sablon> ekle "ŞUBESİ"                         # suffixes to remove (kaldir N, listele)
evrakci sablon ek <sablon> "Firma Ünvanı" acik                   # apply them to this variable
evrakci sablon firma-adi <sablon> "Firma Ünvanı" acik            # this variable names a firm
evrakci sablon ice-aktar paylas.json --birlestir                  # or --atla for a list that differs
evrakci etiket-listesi listele                                    # also: kaldir AD N, sil AD
```

`sablon test` also prints where each label was found and the region read, in mm.

**In the window (Şablonlar).** Select a box and tick **Etikete göre bul**: the box is now a
*search area*. Type the label as it appears on the page into **Etiketler** (one wording per
line), and optionally pick an **Ortak liste**. **Okunacak aralık (mm)** is set with four fields;
the **Sağında** and **Altında** buttons fill a ready range from the label's size as it was found
on the example shown. Until the label has been found there, they assume a label 4 mm high and
22 mm wide at the left edge of the search area (as the command line always does). The range
cannot be dragged on the page yet: only the fields and these two buttons set it. After each
change the example shown is read again: the label it found is outlined and the range it read is
drawn; if the label is missing it says why. **Bütün örneklerde dene** (Ctrl+T) reads every
example. Pages are never reordered: searching for a label only decides where the value is.

**Value shapes (Biçimler).** The **Biçimler…** button in Şablonlar opens a variable's shape list
(`#` digit, `@` letter, `+` one or more). A reading that does not fit is flagged for review. The
shape is checked on the stored value, after suffixes are removed. Adding or removing a shape needs
no new reading: values already read are judged again by the shapes as they are now, in Değerler,
Kontrol and export.

**Shared label lists (Ortak etiket listeleri).** To write the different spellings of one field's
label ("Ünvanı", "Şube ünvanı") once and use them in many templates, choose **Ortak liste** and
**Düzenle…**. Lists travel with an exported template.

**Sensitive area (Hassas alan).** If a section has **Hassas alan** ticked, that area's text stays
out of the exported PDF's *text layer* (it can't be searched or copied). The page image is
unchanged: the area looks the same on paper. On a page where the label is not found, no text
layer is written for that page at all. The value itself is still read: it still appears in
Değerler, in `index.xlsx` and in the file name when the name pattern uses it.

There is no ink or colour filter in this build: stamps and seals are only flagged, not filtered.

| | |
|---|---|
| ![Search by label and the example read](docs/screenshots/label-reading/sablonlar-etiket.png) | ![Shared label list](docs/screenshots/label-reading/etiket-listesi.png) |

### Grouping by content (değere göre bölme)

For scans with one page per PDF where a new document starts when a value on the page changes
(a registry number, say). Mark one or more variables of a template as a **grouping key**; pages
are read, cut where the firm changes (see *Firm linking* below), and the most common reading in
each group wins (a vote).
Close misreads (within the template's tolerance, default 1 character) and spelling
equivalents ("LİMİTED ŞİRKETİ" = "LTD. ŞTİ.") count as the same value. Doubtful cuts are marked
for review, never decided silently.

```bash
evrakci sablon anahtar <sablon> "Sicil No" acik                  # a variable becomes a grouping key
evrakci sablon esdeger <sablon> ekle "LİMİTED ŞİRKETİ" "LTD. ŞTİ."
evrakci sablon benzerlik <sablon> 1                              # tolerance, 0-5 characters
evrakci is olustur "Kasım taramaları" --klasor tarama/ --sirala olusturma   # a whole folder
evrakci is plan-olustur <id> --sablon <sablon> --cikti plan.json  # reads, groups, votes
evrakci is plan-uygula <id> plan.json                            # cuts + values into the job
evrakci is sec <id> kesim                                        # the uncertain cuts
evrakci is disa-aktar <id> --cikti cikti
```

`plan.json` is plain text and may be edited before applying: move a page to the neighbouring
group, or change a group's `value` (a changed value is kept as a correction). A job that changed
since the plan was made refuses it; build the plan again. In the window: **Kontrol → Değere
göre böl…** does the same in one undo step, **Şablonlar** has the grouping key check box and
"Gruplama…" settings, and **Değerler** shows the vote ("Oylama: 3/4 sayfa", the other readings).

A large job can be read in chunks (`--sayfalar 1-500`, then `501-1000`, …), but a plan made over
part of a document cuts at the start of its range and marks that cut uncertain ("Aralık
sınırı"). Finish with one plan over the whole job: the readings are kept in the job, so the final
pass reads nothing again and only groups. `--klasor` takes only the PDFs directly in the folder;
the window's **Klasör ekle** also takes those in its subfolders.

| | |
|---|---|
| ![Gruplama ayarları](docs/screenshots/content-grouping/sablonlar-gruplama.png) | ![Değere göre böl](docs/screenshots/content-grouping/kontrol-bol-diyalog.png) |
| ![Değer kesimleri](docs/screenshots/content-grouping/kontrol-deger-kesimi.png) | ![Oylama](docs/screenshots/content-grouping/degerler-oylama.png) |

**Firm linking (along creation order).** In a template, make a variable **Firma adı** (one
variable cannot be both a grouping key and a firm name). Splitting cuts documents along the pages'
creation order; a document is an unbroken run, and time alone never cuts. Each page gets the firm
of its keys, or else the firm its names belong to, and a new document starts where two
consecutive pages belong to different firms:

- **Sandwich:** everything between two pages of the same firm belongs to that firm, unless a page
  in between carries a trusted key of another firm; then the order is kept, cuts are made around
  that page and both are marked uncertain (`karisik`).
- **Neighbour:** a page with only a firm name that matches no firm (or two) joins the document
  before or after it whose names are within the tolerance; if neither or both are, it stays
  with the previous document and is marked `okunamadi`.
- **Again (`tekrar`):** a firm that appears again later starts a new document there, marked
  uncertain ("Bu firma daha önce de geçti").

A page that carries two firms' keys, or that joins two firms, is marked uncertain. If an
uncertain cut is right, confirm it with **Kesimi onayla** in Kontrol's context menu (command
line: `evrakci is kesim-onayla <id> 57`); the next split will not flag it again. Pages are never
reordered. In the Gruplama… settings, **Kaldırılacak ekler** (suffixes such as "ŞUBESİ",
"LTD. ŞTİ.") are removed from the stored value of the variables that have **Ekleri kaldır**
ticked.
For a firm-name variable with **Ekleri kaldır** ticked, the file name also leaves out the legal
form ("LİMİTED ŞİRKETİ", "A.Ş.") and the branch after it (`1234 - ÖRNEK GIDA SANAYİ`); the value
and index.xlsx keep the whole name.

The values of a document grouped by content are the vote of its pages: a firm's name and number
may stand on any page, not on its first. A long name is read a little differently on each page;
readings that start alike count as one name, and the name of most pages wins. An unsure reading
backs a sure one of the same text. An optional value read on no page (an old name, say) is not on
the document and needs no check.

![Suffixes to remove](docs/screenshots/label-reading/sablonlar-gruplama-ekler.png)

### Review and export

```bash
evrakci is degerler <id> --kontrol              # only documents that need a look
evrakci is deger <id> 3 "Firma Ünvanı" "Örnek Ticaret Ltd. Şti."   # fix a value
evrakci is deger <id> 5 "Kayıt No" --oneri      # accept what OCR suggested
evrakci is disa-aktar <id> --cikti cikti        # named PDFs + index.xlsx
```

- Files are named from the template's pattern. Characters Windows forbids (`< > : " / \ | ? *`)
  are removed, as the design asks (so `2024/15` becomes `202415`), Turkish letters are kept, and
  clashing names get ` (2)`, ` (3)`. A name cut to fit is marked "dosya adı kısaltıldı";
  optional values are shortened before a required one would be.
- A missing or unsure **required** value is never put in a file name: that document is written
  as `belge_NNN.pdf` and marked.
- `index.xlsx` lists every file with its pages, template, values, PDF/A status and the reasons it
  needs a check.
- Export needs an empty folder, so files from an earlier export never mix in.
- Retention: `evrakci ayar saklama sakla` (default, never delete), `disa-aktarinca-sil` (delete
  the job after a full export: every file written with the text layer, `index.xlsx` written,
  nothing to check), or a number of days (e.g. `30`). The day limit counts from the job's last
  change and also deletes jobs that were never exported; it runs when the window starts and on
  `is listele`. A job folder restored from a backup keeps its old date, so open or change it
  before the next start.
- Undo a correction: `evrakci is deger İŞ BELGE AD --geri-al`. Take a template off pages:
  `evrakci is sablon-kaldir İŞ BAS-SON`.

System dependencies for OCR (later steps): Tesseract with the Turkish language pack (`tur`).

## Contributing

Contributions are welcome. Please read [CONTRIBUTING.md](CONTRIBUTING.md). All contributors
sign a short [Contributor License Agreement](CLA.md) on their first pull request.

## License

[AGPL-3.0-or-later](LICENSE). Free for any chamber to use and modify. Anyone who distributes the
app, or runs a modified version as a service for others, must share their source code. Commercial
licenses, support and hosting are available from the maintainer. See [docs/licensing.md](docs/licensing.md).
