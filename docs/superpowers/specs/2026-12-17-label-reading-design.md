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
   comparison key is within `max(1, len // 6)` edits of the label's key. The first variant that matches wins;
   among several matches of that variant, the one closest to the search area's top-left wins (reading order).
3. **Place the value region** from the matched label's pixel box and the section's `range_mm`: the rectangle
   `x0..x1` mm from the label's right edge and `y0..y1` mm from the label line's top edge, converted with the
   page's DPI and clipped to the page. Two quick fills set the range for the common cases:
   - **Sağında** (right): `(1, -1, 80, line height + 1)`, the rest of the label's line, 80 mm long;
   - **Altında** (below): `(-label width, line height, search area's right edge, line height + 12)`, the line
     under the label.
   The user then widens or moves the range on the example page; the range, not the quick fill, is stored.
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
the value. The full-page text layer added at export is unchanged (it is the searchable PDF, not a field value).

If the owner meant that sensitive areas must not be OCR'd page-wide at all (privacy), that is a separate rule —
see open question Q3.

### 4.3 Coloured ink

`ink="koyu"` drops pixels whose saturation is above a threshold before binarising the region (HSV; threshold 0.35,
fixed in code — it is a property of ink, not a field value). It only acts on colour scans; on grey scans it changes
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

## 10. Defaults taken (owner to confirm)

1. The search area defaults to the whole page; the user narrows it when a label repeats.
2. Label match allowance: `max(1, len // 6)` edits on the comparison key; each edit costs 10 % confidence.
3. Several matches: reading order (top-left first) wins, flagged with lower confidence.
4. The value is read again from the crop, not taken from the page words.
5. Strip: label line height + 15 %, row ink threshold 5 %, ends at a blank gap of 8 mm (user-settable) or the
   the range's right end.
11. A suffix is removed only at the end of a value, once, longest first; only on variables that opt in.
12. Quick fills: Sağında = rest of the line, 80 mm; Altında = the next line, 12 mm tall.
6. Coloured-ink removal is off by default.
7. A value that fails its shapes is flagged, never changed; a one-substitution fix is only a suggestion.
8. A grouping key that fails its shapes counts as unreadable: it never cuts on its own.
9. A template with label sections is saved as format version 2 so older versions refuse it.
10. Shapes are not part of the template revision (no re-read when shapes change).

## 11. Open questions for the owner

Answered on 2026-12-17 (see §0): range instead of a side (was part of §3), suffixes in the output (Q1), the file
named from yeni ünvan (Q2, first half), hüviyet optional (Q4), label lists shared and per template (Q5), trial
first (Q6).

- **Q2 (second half) Eski/yeni ünvan and splitting.** May a change in eski or yeni ünvan start a new document
  (mark it as a grouping key), or are they only voted and used for naming?
- **Q3 Sensitive areas.** Is reading the value only from the strip enough, or should those areas also be left out
  of (blanked in) the searchable text layer of the exported PDF, so their text cannot be searched or copied?

## 12. Trial before building (owner said yes)

A throwaway script (not committed) runs only steps 1–3 of §3.2 on real scans: page OCR, label search with a few
label variants per field, and the value range. It reports, per field: pages where a label was found, where none was
found, and where two were found; and saves crops of the found label and range for eyeballing. Scans stay outside
git (`data/`, git-ignored). Results go in this section before any code is written.

Status: not run yet — no real scans were found on the development machine; waiting for their location.
