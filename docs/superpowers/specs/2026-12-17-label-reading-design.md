# Label-anchored reading, strip reading and value shapes — design

Date: 2026-12-17. Status: design only, no code. Builds on `feat/content-grouping`
(`docs/superpowers/specs/2026-12-16-content-grouping-design.md`).

Owner's notes this answers (checked against the branch on 2026-12-17):

1. A field is found by its **label**, wherever it sits on the page, with label variants
   (Ünvan: "şube ünvanı", "işletmenin ünvanı", "firmanın ünvanı"; İşyeri adresi: "adres", "işyeri adresi", …),
   and the text beside the label is read.
2. **Stamped or sensitive areas** are read only from a narrow strip placed by pixels — a horizontal band right
   after the label — not from whole-page OCR. Research on how to place it.
3. A **value-shape check**: Ticaret Sicil No is 3–4 digits, or "Place/number" ("Orhangazi/3000", "Gemlik/300").

Rules that bind this design (owner, 2026-12-16):

- No hardcoded field values. Labels, shapes, strip sizes are user template settings. The code knows no field
  names, no label words, no place names.
- The backend runs on its own from the CLI; the window gets options inside existing screens (Şablonlar), no new
  static screen.
- Defaults take the safer option and are listed in §10 for the owner to confirm.

Owner answers of 2026-12-17 are folded in (§0); questions still open are in §11.

## 0. Owner decisions (2026-12-17)

- **The value is read from a range, not a fixed side.** After the label is found, what is read is a rectangle the
  user sets relative to the label (§3.1 `range_mm`); "to the right" and "below" are only quick fills of that range.
- **Suffix removal applies to the output too.** "Kaldırılacak ekler" come off the stored value, so naming,
  index.xlsx and export use the cleaned value, not only page comparison (§5.3).
- **The file is always named from yeni ünvan.** Eski and yeni ünvan are two variables read by their own labels;
  the file-name pattern uses the yeni one (`{Yeni_Unvan}` or whatever the user calls it). Nothing in code picks
  between them. Whether either may split a document is still open (§11 Q2).
- **Hüviyet stays optional.** No conditional "required unless" rule.
- **Trial first.** Label finding is measured on a few real scans before building (§12).
- **Label lists: both shared and per template.** A shared list per field type holds the general variants everyone
  uses; each template adds the variants only it needs (§3.3).
- **Sensitive areas are left out of the exported PDF's text layer** (§4.2): a section marked "Hassas alan" has its
  region blanked in the searchable layer, so its text cannot be searched or copied from the export.
- **Ünvan must be linked to the other keys** so that pages carrying only an ünvan (e.g. a first page) still land in
  the right document. **Chosen: Option B (link values that appear together) plus Option A's neighbour rule for
  pages that carry only an ünvan** (§13.1).

---

## 1. Where this fits

Today a variable has `sections`: each is `(page, box_mm)`, a fixed box in millimetres; sections are tried in order
and the first confident reading wins (`templates/read.py: read_document`). Content grouping reads every page with
the same function (`runs.read_pages`). Everything downstream — vote, cuts, naming, export, `plan.json` — sees only
`VariableValue`s, so **this design changes only how a section turns a page into text**. Grouping, voting, plans,
naming and export are untouched.

The OCR engines already give what label search needs: `OcrEngine.read_page(image) -> list[Word]` with a pixel box
and a confidence per word (Tesseract and RapidOCR both implement it), and `read_region(crop) -> Reading` for a
crop.

## 2. Research: ways to place a field on a scanned form

Written from established document-analysis practice; no web research was run for this draft. Ranked by fit for
Evrakçı (offline, Windows, small install, Turkish, staff who are not technical).

| Approach | How it works | Fit |
|---|---|---|
| **Fixed zone** (today) | A box in mm on a given page. | Exact on one layout, breaks when the form shifts or another issuer's layout is used. Kept. |
| **Anchor + offset** (chosen) | OCR the page into words with boxes; find the label words; the value is in a region placed relative to the label (to its right, or below). This is how commercial zonal-capture tools handle "key: value" forms. | Works across layouts and shifts; needs only word boxes we already have. |
| **Same OCR line** | Take the words on the label's text line after the label. | Simple, but a stamp or a second column on the same line is swallowed. Used only as a fallback inside the anchor region. |
| **Projection profile** (row/column ink sums) | Sum dark pixels per row and per column inside a band; text lines are row peaks, gaps between words/columns are column valleys. Classic layout analysis. | Cheap and deterministic. Used to place the **strip** (§4): find the label line's exact vertical extent and where the value ends. |
| **Ink-colour separation** | Stamps are usually blue/violet/red; body text is black. Drop pixels whose hue is saturated before OCR. | Helps only on colour scans. Optional per section, off by default (§10). |
| **Connected components / morphology** | Group ink blobs; remove ruled lines and large round blobs (stamps). | Useful later for stamps on black-and-white scans; not needed for a first version. |
| **Learned layout models** (LayoutLM-style, Donut) | A neural model labels key/value pairs. | Rejected: large downloads, GPU-hungry, hard to ship in the Windows installer, opaque to staff. |

**Finding the label in noisy OCR.** Labels are misread like any text ("UNVANI", "Ünvanı", "ÜNVAN I"). Matching
uses the comparison key the branch already has (`runs.compare_key`: NFC, Turkish upper case, only letters and
digits), applied to a sliding window of 1–N consecutive words on one line, and an edit distance allowance per
label (§3.2). Multi-word labels ("İŞYERİ ADRESİ") are matched as one phrase, so "ADRES" alone and "İŞYERİ ADRESİ"
can both be listed, longest first.

## 3. Label sections

### 3.1 Model

`Section` gains an optional anchor. A section is either a **box** (today) or a **label** section:

```
Section(page, box_mm)                                    # unchanged: fixed box
Section(page, box_mm, anchor=Anchor(...))                # label section
Anchor(
    labels: list[str],          # user-entered variants, e.g. ["Şube ünvanı", "İşletmenin ünvanı", "Ünvanı"]
    range_mm: (x0, y0, x1, y1), # the value region in mm, measured from the label: x from the label's right
                                # edge, y from the label line's top edge; negative values allowed
    strip: bool = False,        # read only a pixel strip after the label (§4)
    ink: "hepsi" | "koyu" = "hepsi",  # "koyu": ignore coloured ink (stamps) inside the region (§4.3)
)
```

For a label section, `box_mm` becomes the **search area**: the label is looked for only inside it (default the
whole page). This keeps one field from catching the same label elsewhere (e.g. "Ünvanı" in a footer) and costs
nothing to explain: "Etiket bu alanda aranır."

### 3.2 Reading a label section

1. **Page words.** OCR the page once with `read_page`; cache the words per page image for the document (and in
   grouping, per page), so several label sections on one page share one OCR pass. This is the owner's
   "full-document OCR first, then placement".
2. **Find the label.** Words inside the search area, grouped into lines (words whose vertical centres are within
   half a word height). For each label variant, longest first, slide over each line; a phrase matches when its
   comparison key is within `max(1, len // 6)` edits of the label's key. **All variants are searched; the match
   closest to the search area's top-left wins (reading order)**, and a longer variant only breaks a tie at the same
   spot. (Changed after the trial, §12: "longest variant first" let a footer sentence containing "Ticaret ünvanı"
   beat the real "Ünvanı:" label above it.)
3. **Place the value region** from the matched label's pixel box and the section's `range_mm`: the rectangle
   `x0..x1` mm from the label's right edge and `y0..y1` mm from the label line's top edge, converted with the
   page's DPI and clipped to the page. Two quick fills set the range for the common cases:
   - **Sağında** (right): `(1, -1, search area right edge, line height + 1)`, the rest of the label's line up to the search area's right edge (was a fixed 80 mm, too short for long ünvans);
   - **Altında** (below): `(-label width, line height, search area's right edge, line height + 12)`, the line
     under the label.
   The user then widens or moves the range on the example page; the range, not the quick fill, is stored.
   **Within a range to the right of the label, reading also stops at the first blank gap** (the gap rule of §4.1,
   8 mm), so stray marks and a second column far to the right are not appended to the value (trial, §12).
4. **Read the value.** Crop the region and call `read_region` (with the existing region preprocessing), exactly
   as a box section does today. Reading the crop again is more accurate than reusing the page words, and keeps one
   reading path.
5. **Strip leftovers.** If the value text starts with label debris (":", "-", the tail of the label), it is removed
   by the template's existing equivalents only when the user lists them (no built-in punctuation list beyond
   leading `:`/`-`/`.` and spaces, which are layout, not field values).

Outcomes, as `SectionReading.problem` texts (Turkish, shown in Değerler like today's `NO_PAGE`/`OUTSIDE`):

- label not found → `"Etiket bulunamadı: <variants>"`, confidence 0, next section is tried;
- label found but region empty → `"Etiketin yanında yazı yok."`, confidence 0.

The section's confidence is the region reading's confidence, so `min_confidence`, flags, suggestions and the vote
work unchanged. A label match with edits lowers it: `confidence × (1 − 0.1 × edits)`, so a doubtful label never
yields a confident value.

### 3.3 Shared and per-template label lists (owner decision)

- **Shared lists** ("Ortak etiket listeleri") live outside any template, next to the templates in the user's data
  folder (`etiket_listeleri.json`, written like the template store: temp file, then replace). Each list has a
  user-given name, the field type (e.g. "Ünvan", "Adres"), and its variants. The code ships none: an empty file
  until people add lists.
- **A label section** keeps its own `labels` (variants only this template needs) and may name one shared list
  (`Anchor.shared: str | None`). The labels searched are the union of both, longest first, duplicates (by
  comparison key) dropped.
- **Revision.** `template_revision` includes the *resolved* variants (own + shared contents), so adding a variant to
  a shared list re-reads pages of every template that uses it, and only those.
- **Moving templates between machines.** `sablon disa-aktar` embeds a copy of each shared list the template uses;
  `sablon ice-aktar` adds missing lists, and for a list that exists with other variants asks to merge (CLI:
  `--birlestir`/`--atla`) instead of overwriting either.
- **Deleting a shared list** that templates still use is refused, naming those templates.
- **CLI:** `etiket-listesi olustur AD --tur Ünvan`, `etiket-listesi ekle AD "Şube ünvanı"`,
  `etiket-listesi kaldir AD N`, `etiket-listesi listele [AD]`, `etiket-listesi sil AD`; `sablon etiket … --ortak AD`.
- **Window:** in the Şablonlar section editor, next to **Etiketler**, an **"Ortak liste"** drop-down and a
  **"Düzenle…"** button opening a small dialog for that list (same pattern as "Gruplama…"); no new screen.

### 3.4 Template revision and compatibility

- `template_revision` includes the anchor (labels, range, strip, gap, ink): changing them changes what is read,
  so pages read before are read again by grouping and "Yalnızca eksikleri oku".
- A template that uses **any** label section is written as `TEMPLATE_FORMAT_VERSION = 2`; one without stays 1. An
  older Evrakçı refuses a version-2 template ("Bu şablon daha yeni bir Evrakçı ile yapılmış.") instead of silently
  reading the search area as a fixed box.

## 4. Strip reading (stamped or sensitive areas)

A label section with `strip=True` reads a **narrow band** instead of a generous region, for fields where a stamp,
signature or neighbouring column overlaps the area, or where the owner wants nothing but the value line read.

### 4.1 Placing the strip

Inside the value range of §3.2 (a strip runs along the label's line, so it needs a range whose `x0` is right of
the label; a range wholly below the label with strip on is refused with a message):

1. **Vertical extent.** Take the label's pixel box, widen it by 15 % of its height, and compute the row profile
   (dark pixels per row) of that band in the binarised page. The strip is the run of rows around the label's
   centre whose ink exceeds 5 % of the row width, plus 2 px — the label's own text line, measured, not guessed.
2. **Horizontal end.** Walk the column profile of that band from the label's right edge to the right. The strip
   ends at the first gap of blank columns wider than `gap_mm` (default 8 mm, user-settable) after some ink has
   been seen, or at the range's right end (`x1`). A wide blank gap means "the value ended, what follows is another column or a
   stamp edge".
3. **Read** the strip crop with `read_region`.

This is the owner's "scan a horizontal row of pixels after the label".

### 4.2 What "only by placement" guarantees

For a strip section the value comes **only** from the strip crop. Page words are used to find the label, never as
the value.

**Hassas alan (owner decision, 2026-12-17).** A label section can be marked `sensitive=True` ("Hassas alan"). At
export, the text layer of that page is made without the words inside the section's value region (or strip): the
region is painted white on the copy of the page image the text layer is OCR'd from, so its text is neither searched
nor copied. The visible page image is not changed. The value is still read for naming and Değerler (it is needed
there); index.xlsx shows it unless the owner later asks otherwise. A page whose label was not found has nothing to
blank and is listed in the export checks ("Hassas alan bulunamadı"), so a missed area is never silent.

### 4.3 Coloured ink

`ink="koyu"` drops coloured ink before binarising the region. **The trial (§12) showed that dropping every
saturated pixel fails**: where a stamp overlaps text the black letters turn bluish and are dropped too (0 of 7
stamped fields read on colour scans). The filter must keep every dark pixel whatever its hue and drop only
saturated pixels that are lighter than the text (e.g. saturation > 0.35 and value > 0.45); this is untested and
must be measured before it ships. It only acts on colour scans; on grey scans it changes
nothing. Default `hepsi` (keep all ink), because dropping ink can also drop a coloured handwritten value.

## 5. Value shapes

### 5.1 Model

`Variable` gains `shapes: list[str]` (empty = no check). A shape is a short mask the user types:

| Mask | Means |
|---|---|
| `#` | one digit |
| `@` | one letter (Turkish letters included) |
| `+` after `#` or `@` | one or more of it |
| anything else | itself (`/`, `-`, `.`, space) |

Ticaret Sicil No in the owner's notes is `###`, `####`, `@+/#+`. Nothing about sicil numbers is in the code; the
masks live in the user's template. Matching ignores case and surrounding spaces; a value matches if any one shape
matches all of it.

### 5.2 What a shape does

- **Flag.** A confident reading that matches no shape is flagged ("Biçime uymuyor: ###, ####, @+/#+"), like a low
  confidence reading. It is never changed silently.
- **Next section.** A reading that matches no shape does not end the section loop: the next section is tried, so a
  box section and a label section can back each other up.
- **Suggestion.** If exactly one substitution of commonly confused characters makes the value match
  (`O→0`, `I/l→1`, `S→5`, `B→8`, `Z→2`, and back for `@` positions), that fixed text becomes the `suggestion`
  (the reviewer accepts it with Enter, as today). Confusion pairs are a property of OCR, not of a field.
- **Vote.** In grouping, readings that match no shape do not count in the vote when at least one reading matches;
  if none matches, the vote runs as today and the result stays flagged.
- **Grouping key.** A page whose key reading matches no shape is treated like an unreadable key (it stays in the
  current run, marked `okunamadi`), so a misread sicil number never starts a new document by itself.

### 5.3 Suffix removal in the stored value (owner decision)

`Template.strip_suffixes: list[str]` ("Kaldırılacak ekler"), user-entered, e.g. "ŞUBESİ", "MERKEZİ". After a
variable is read, a listed text at the **end** of the value (Turkish case ignored, trailing spaces and punctuation
around it ignored) is removed, longest first, once. The cleaned text is the stored value, so naming, index.xlsx,
the vote and export all use it. The raw reading stays in `SectionReading.text`, so Değerler can show what was on
the page. Which variables it applies to is per variable (`Variable.strip_suffixes: bool`, default off), so a
suffix list for Ünvan never cuts an address. Because it changes stored values, the list **is** part of
`template_revision` (pages are re-read, which also re-cleans them).

`template_revision` does **not** include shapes (they do not change what is read, only how it is judged), so
adding a shape does not force a re-read; the vote and flags are recomputed on the stored readings.

## 6. CLI

Under `evrakci sablon` (existing group), all optional:

```
sablon etiket   SABLON DEGISKEN BOLUM --etiket "Şube ünvanı" --etiket "Ünvanı"
                [--aralik X0 Y0 X1 Y1 | --sag | --alt] [--serit] [--bosluk MM] [--murekkep hepsi|koyu]
sablon ek       SABLON ekle "ŞUBESİ" | kaldir N | listele    # Kaldırılacak ekler
sablon ek       SABLON DEGISKEN acik|kapali                # apply them to this variable
sablon etiket   SABLON DEGISKEN BOLUM --kaldir          # back to a plain box section
sablon bicim    SABLON DEGISKEN ekle "####" | kaldir N | listele
sablon test     ...                                      # existing "try on an example", now also prints
                                                         # where each label was found and the region in mm
```

`BOLUM` is the section's number as `sablon goster` prints it. Errors are one Turkish sentence and exit 2, as the
other `sablon` commands.

## 7. Window (existing Şablonlar screen only)

- The section editor already shows a box drawn on the example page. It gains a **"Etikete göre bul"** check box.
  When on, the drawn box is labelled "Arama alanı", and fields appear under it: **Etiketler** (one per line),
  **Okunacak aralık (mm)** (four numbers, with **Sağında** / **Altında** buttons that fill them), plus
  **"Yalnızca şerit oku"** with **Boşluk (mm)**, and **"Renkli mürekkebi yok say"**. The range is also drawn on
  the example page and can be dragged.
- The "Gruplama…" dialog (already on this branch) gains **"Kaldırılacak ekler"**, and each variable a
  **"Ekleri kaldır"** check box.
- On the example page, after "Dene", the found label is outlined and the value region (or strip) is drawn, so the
  user sees what will be read. A missing label shows the problem text where the region would be.
- The variable's inspector gains **"Biçimler"**: a small list with Ekle/Kaldır, and a one-line hint
  "`#` rakam, `@` harf, `+` bir ya da daha çok".
- No new window, no new tab; access keys follow the shortcut audit (no existing key moves).

## 8. Errors and edge cases

- Label found twice in the search area: reading order wins (top-left first); the problem text notes
  "Etiket birden çok yerde bulundu" and confidence is lowered by 10 %, so the user narrows the search area.
- Rotated page: label search runs on the page as rendered (after the page's rotation), like box sections.
- Skewed scan: the row profile tolerates a small skew because the band is widened (§4.1); a strongly skewed page
  falls back to the plain `sag` region.
- Engine without word boxes: both engines provide them; an engine that returns no words makes every label section
  "Etiket bulunamadı", never a crash.
- Speed: one page OCR per page is the main new cost (≈1–2 s a page with Tesseract). Box-only templates do not run
  it; a template runs it only for pages that have a label section.

## 9. Testing

All with synthetic pages (`samples/synthetic/`, the `synthetic.py` helper), never real member data.

- Label variants: the same value under "Şube ünvanı", "İşletmenin ünvanı", "Firmanın ünvanı" at different
  positions is read by one section with three labels.
- Misread label ("UNVANI", "Ünvanı:") still matches; a label two words away from a variant does not.
- Shifted layout: the label moved 30 mm down still reads; a fixed box would not (pinned as a comparison).
- Strip: a coloured stamp overlapping the line below and a second column 10 mm to the right are not read; with
  `ink="koyu"` a stamp crossing the value line is removed on a colour page and ignored on a grey page.
- Shapes: `###`, `####`, `@+/#+` accept "123", "1234", "Gemlik/300", "Orhangazi/3000"; reject "12", "12345";
  "Gem1ik/300" gets no suggestion (two classes), "12O4" gets suggestion "1204".
- Grouping: a misread key that fails its shape does not cut; the vote ignores non-matching readings.
- Compatibility: a template with a label section is saved as version 2; a version-1 loader refuses it; a
  box-only template stays version 1 and byte-identical.
- `template_revision` changes with any anchor field and not with shapes.

## 10. Defaults taken (confirmed by the owner, 2026-12-17)

1. The search area defaults to the whole page; the user narrows it when a label repeats.
2. Label match allowance: `max(1, len // 6)` edits on the comparison key; each edit costs 10 % confidence.
3. Several matches: reading order (top-left first) wins, flagged with lower confidence.
4. The value is read again from the crop, not taken from the page words.
5. Strip: label line height + 15 %, row ink threshold 5 %, ends at a blank gap of 8 mm (user-settable) or the
   the range's right end.
11. A suffix is removed only at the end of a value, once, longest first; only on variables that opt in.
12. Quick fills: Sağında = rest of the line, to the search area's right edge; Altında = the next line, 12 mm tall.
6. Coloured-ink removal is off by default.
7. A value that fails its shapes is flagged, never changed; a one-substitution fix is only a suggestion.
8. A grouping key that fails its shapes counts as unreadable: it never cuts on its own.
9. A template with label sections is saved as format version 2 so older versions refuse it.
10. Shapes are not part of the template revision (no re-read when shapes change).

## 11. Open questions for the owner

Answered on 2026-12-17 (see §0): range instead of a side, suffixes in the output (Q1), the file named from yeni
ünvan (Q2, first half), sensitive areas out of the text layer (Q3), hüviyet optional (Q4), label lists shared and
per template (Q5), trial first (Q6).

Answered later the same day: ünvan linking — Option B plus the neighbour rule (§13.1).

Nothing is open in this list; what remains before building is in §14.

## 12. Trial (2026-12-17, generated pages)

Real scans could not be provided, so the trial ran on **generated** A4 form pages at 300 dpi: four fields (Ünvan,
Sicil, VKN, Adres) with labels drawn at random from the variant lists (with or without ":"), random positions,
value to the right or on the line below, ±1.2° tilt, scanner noise, half grey and half colour, a footer sentence
that repeats "ticaret ünvanı" on some pages, and a blue round stamp over one value on about a third of the pages.
Tesseract (tur, the app's engine) did the page OCR and the region reads. Script: a throwaway in the session's
scratch folder, not committed.

Results, 40 pages, 160 fields (second run, after the reading-order fix):

| | Label found | Value exact | Value within 1 character |
|---|---|---|---|
| All fields | 159 / 160 | 114 / 160 (71 %) | 128 / 160 (80 %) |
| Value right of label, no stamp | 110 / 110 | 83 / 110 (75 %) | 95 / 110 (86 %) |
| Value below label, no stamp | 36 / 36 | 29 / 36 (81 %) | 31 / 36 (86 %) |
| Stamp over the value | 13 / 14 | 2 / 14 | 2 / 14 |

First run (labels tried longest first): 158 / 160 found, but on 3 pages the footer sentence was taken for the
Ünvan label, so the value read was the footer. Fixed in §3.2 by reading order across all variants.

What went wrong, most common first:

1. **Extra text appended to the value** (`7157461338 APA c.`, `4333 EN`, `… Şirketi EL`): the range caught stray
   marks or the next line. Value shapes (§5) reject these for Sicil and VKN; for text fields the gap rule now ends
   every right-hand range (§3.2).
2. **Turkish letters misread** (`Orhanaazi`, `BURDA`, `Şti → Sti`, `LTD → ITD`): this is what the vote across pages
   and the tolerance already handle in grouping; one page alone stays flagged.
3. **Stamps**: a stamp over the value destroys the reading (2 of 14). The strip alone does not help, and the first
   coloured-ink filter made it worse (§4.3). Stamped fields need a better ink filter, or must be expected to be
   flagged for staff.
4. One label was missed under a stamp.

What this trial **cannot** tell about real scans: how real labels are worded (only listed variants were drawn),
real stamps and signatures, photocopy and fax quality, ruled boxes and tables around fields, two-column layouts,
values that wrap onto a second line (long addresses), handwriting, and real fonts. Label finding at 99 % here is an
upper bound; the real rate can only be measured on real pages.

## 13. Linking ünvan to the other keys (Q2, owner to choose)

Problem: some pages carry only an ünvan (a cover or first page), others only a sicil number or VKN, and a firm can
show both an eski and a yeni ünvan. Today a page with no readable key stays with the **previous** run, so a cover
page with only the next firm's ünvan is put into the wrong document.

This is a known problem under the names *record linkage* or *entity resolution* (finding which records belong to
the same entity) and, for page streams, *page stream segmentation* (finding where documents start). Three ways:

**Option A — Two passes: keys first, then attach by ünvan.** Split by Sicil No / VKN as now. Then each page without
a key is compared by ünvan (comparison key, tolerance, equivalents) with the voted ünvan of the run before and the
run after it, and joins the closer one; if neither is close it stays flagged. Eski and yeni ünvan both count.
*For:* small change to today's code, easy to explain ("a page with only a name joins the neighbour with that
name"). *Against:* two different firms with no keys at all in a row cannot be told apart; a name close to both
neighbours stays flagged.

**Option B — Link everything that appears together (union-find).** Every value read on a page (Sicil, VKN, eski and
yeni ünvan) is a node; values read together on one page are joined. The joined groups are firms: one firm's Sicil,
VKN and both its names end up in one group, even if they never appear on the same page, as long as some page links
them. A page belongs to the firm whose group holds any of its values; consecutive pages of different firms start a
new document. This is the classic approach of finding connected components over pairwise links, used for company
entity resolution. *For:* uses every page, handles eski/yeni naturally, also catches the same firm appearing twice
in the stream. *Against:* one bad reading can join two firms (over-merge); needs a guard — link only confident,
shape-valid values, and flag a group that ends up with two different Sicil numbers.

**Option C — Score each page against the current document (probabilistic matching).** Each field gives evidence:
Sicil or VKN agreeing is strong, ünvan similarity is medium, address is weak; disagreement counts against. A new
document starts when the total falls below a threshold. This is the Fellegi–Sunter model behind tools like Splink.
*For:* handles partial pages and conflicting fields in one rule. *Against:* weights and a threshold must be set and
tuned (per template), results are harder to explain to staff, and these tools are known to do worse on company
names than on people without careful normalisation.

**Suggestion at the time:** Option A first, because the runs are already contiguous in creation order and A
fixes the actual failure (name-only cover pages) with little new code. Add B's group check later only if real jobs
show the same firm split across distant places. C is the most flexible but needs tuning data we do not have yet.

Sources: Monge and Elkan's connected-components framing and union-find clustering for company names
(<https://arxiv.org/pdf/2610.05573>, <https://arxiv.org/pdf/2008.04443>,
<https://www.cse.unr.edu/~hkardes/pdfs/organizationEntityResolution.pdf>); Fellegi–Sunter and Splink, including
its note on company names (<https://Www.wikipedia.org/wiki/Record_linkage>, <https://pypi.org/project/splink/3.7.1>);
page stream segmentation (<https://arxiv.org/pdf/1710.03006.pdf>, <https://arxiv.org/pdf/2408.11981.pdf>).

### 13.1 Decision (owner, 2026-12-17): Option B plus the neighbour rule

**Roles, set by the user per variable** (no field names in code). A variable that takes part in linking has one of
two roles:

- **Anahtar** (key): a value that identifies one firm exactly, such as Sicil No or VKN. This is the existing
  "Gruplama anahtarı" check box.
- **Ad** (name): a value that names a firm but can vary or be shared, such as eski and yeni ünvan. A new check box
  "Firma adı" in the same place. Names are compared with the comparison key, equivalents, suffix removal and the
  tolerance.

Variables with neither role (address, hüviyet, …) are read and voted but never link or cut.

**Linking (union-find).** Pages are taken in creation order. Each confident value is a node, named by its variable
and its comparison key; values of one variable within the tolerance are the same node. All nodes read on one page
are joined. The joined groups are firms: a firm's Sicil No, VKN, eski ünvan and yeni ünvan end up in one group as
long as some pages tie them together, even if no single page shows all of them.

**Safeguards against one misread value tying two firms together:**

1. **Only trusted values link.** A value links only if it is at least `min_confidence` and passes its value shapes
   (§5). Other values can still place a page in a group (by lookup) but never join two groups.
2. **One key value per firm.** A group may hold only one Sicil No and one VKN (one value per key variable, within
   the tolerance). A join that would put two different Sicil numbers in one group is refused, and the page is
   flagged `karisik` ("Bu sayfada iki firmanın anahtarı var").
3. **Names never join firms on their own.** Two groups merge only through a key. A page that shows a name of group
   X and a key of group Y does not merge X and Y when X already has its own key; it is flagged `karisik`. A page
   with only names joins the group whose name it matches.
4. **A single bridge is not trusted.** If a page would merge two groups that each already rest on two or more pages,
   the merge is held back and the page is flagged ("Bu sayfa iki firmayı birleştiriyor"). Staff confirm or split.
5. **Staff win.** A staff cut (`elle`) and a removed cut (`kaldirildi`) are kept as today, whatever the links say.
6. **Same answer every time.** Pages are processed in creation order with ties broken by page order, so the same
   job and template always give the same groups.

**Cutting — creation order is the backbone (owner, 2026-12-17).** Files are in creation order (date and time, as
Windows Explorer sorts them) and that order is never changed: a document is always an unbroken run in it. Linking
only decides *where along that order* runs begin and end; it never moves a page and never joins pages that are not
next to each other in the order. Each page gets the firm of its key values; if it has none, the firm its name
values belong to.

- **Between two pages of the same firm, everything belongs to that firm** ("sandwich" rule): if pages *i* and *j*
  belong to firm X and no page between them belongs confidently (by a trusted key, safeguard 1) to another firm,
  pages *i..j* are one document, whatever the pages in between show (no key, a name only, an unreadable page, a
  misread key that fails its shape or confidence).
- If a page between them does carry a trusted key of another firm Y, the order is kept and cuts are made around it,
  and both cuts are flagged `karisik` ("X firmasının sayfaları arasında Y'nin anahtarı var") for staff to check —
  never resolved silently.
- A new document starts where two consecutive pages belong to different firms.
- A firm that appears again further on (after other firms' documents) starts a new document there; that document is
  flagged `tekrar` ("Bu firma daha önce de geçti: s. …").
- **Time alone never cuts.** Several documents can be scanned within the same second (e.g. 10.36.12 to 10.36.14),
  so timestamps give the order, not the boundaries.

**Neighbour rule (pages with only an ünvan, Option A).** A page whose name values match no group, or match two,
is compared with the voted names (eski and yeni) of the document before and the one after it. It joins the closer
one if that one is within the tolerance and the other is not; otherwise it stays where it is (with the previous
document, as today) and is flagged `okunamadi`. This is what puts a name-only cover page in front of its own
firm's pages. A page with no key and no name at all stays with the previous document, as today.

**What changes in the grouping already on this branch.** `runs.propose_groups` places cuts by firm instead of by
key change. The uncertain reasons gain `tekrar` and the two new `karisik` details. Vote, plan file, staff marks,
naming and export are unchanged; `plan.json` gets a firm number per document so the plan shows which documents
are the same firm.

## 14. Status before building (2026-12-17)

- **Defaults confirmed** by the owner: §10 of this design, the choices in §13.1, and the content grouping defaults
  (spec 2026-12-16 §12).
- **Stamps [default, owner may change]:** this build ships **without** the coloured-ink filter. Stamped values are
  expected to come out low in confidence or to fail their shapes, and are flagged for staff by the existing rules.
  The corrected filter (§4.3) is later work, to be measured first. `ink` is not added to the model in this build.
- **Real scans:** none will be provided. The label-finding rate (§12) is measured on generated pages only and is an
  upper bound; the build relies on flags and staff review for what the trial cannot show.
- **Same-second order (checked in code, `pipeline/inputs.py: sorted_pdfs`):** files are sorted by the full creation
  timestamp (sub-second precision, as Explorer sorts by date), so files created within one second keep their real
  order; only exactly equal timestamps fall back to natural name order (`tarama_2` before `tarama_10`), which is
  stable and is also how Explorer breaks ties by name. One gap found: on Windows with Python 3.11 `st_birthtime`
  does not exist and the code falls back to the *modification* time; Windows keeps creation time in `st_ctime`
  there. The installer bundles Python 3.12, so shipped builds are right; the plan fixes the 3.11 path.
- **I9** (clearing a checked uncertain mark) is part of the plan.
- **Implementation plan:** `docs/superpowers/plans/2026-12-17-label-reading.md`.
