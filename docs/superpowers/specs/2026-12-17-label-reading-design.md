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

Not in this design (open questions, §11): suffix removal in the stored value and the file name, and eski/yeni
ünvan as a pair.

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
    side: "sag" | "alt",        # value to the right of the label, or below it
    reach_mm: float,            # how far the value region extends from the label (sag: width, alt: height)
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
3. **Place the value region** from the matched label's pixel box:
   - `sag`: from the label's right edge (+1 mm) to `reach_mm` further right; vertically the label line's height
     plus 25 % above and below.
   - `alt`: from the label's bottom edge to `reach_mm` below; horizontally from the label's left edge to the
     search area's right edge.
   The region is clipped to the page.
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

### 3.3 Template revision and compatibility

- `template_revision` includes the anchor (labels, side, reach, strip, ink): changing them changes what is read,
  so pages read before are read again by grouping and "Yalnızca eksikleri oku".
- A template that uses **any** label section is written as `TEMPLATE_FORMAT_VERSION = 2`; one without stays 1. An
  older Evrakçı refuses a version-2 template ("Bu şablon daha yeni bir Evrakçı ile yapılmış.") instead of silently
  reading the search area as a fixed box.

## 4. Strip reading (stamped or sensitive areas)

A label section with `strip=True` reads a **narrow band** instead of a generous region, for fields where a stamp,
signature or neighbouring column overlaps the area, or where the owner wants nothing but the value line read.

### 4.1 Placing the strip

Inside the `sag` region of §3.2 (strip is only for `side="sag"`; `alt` with strip is refused with a message):

1. **Vertical extent.** Take the label's pixel box, widen it by 15 % of its height, and compute the row profile
   (dark pixels per row) of that band in the binarised page. The strip is the run of rows around the label's
   centre whose ink exceeds 5 % of the row width, plus 2 px — the label's own text line, measured, not guessed.
2. **Horizontal end.** Walk the column profile of that band from the label's right edge to the right. The strip
   ends at the first gap of blank columns wider than `gap_mm` (default 8 mm, user-settable) after some ink has
   been seen, or at `reach_mm`. A wide blank gap means "the value ended, what follows is another column or a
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

`template_revision` does **not** include shapes (they do not change what is read, only how it is judged), so
adding a shape does not force a re-read; the vote and flags are recomputed on the stored readings.

## 6. CLI

Under `evrakci sablon` (existing group), all optional:

```
sablon etiket   SABLON DEGISKEN BOLUM --etiket "Şube ünvanı" --etiket "Ünvanı" [--yon sag|alt]
                [--uzunluk MM] [--serit] [--bosluk MM] [--murekkep hepsi|koyu]
sablon etiket   SABLON DEGISKEN BOLUM --kaldir          # back to a plain box section
sablon bicim    SABLON DEGISKEN ekle "####" | kaldir N | listele
sablon test     ...                                      # existing "try on an example", now also prints
                                                         # where each label was found and the region in mm
```

`BOLUM` is the section's number as `sablon goster` prints it. Errors are one Turkish sentence and exit 2, as the
other `sablon` commands.

## 7. Window (existing Şablonlar screen only)

- The section editor already shows a box drawn on the example page. It gains a **"Etikete göre bul"** check box.
  When on, the drawn box is labelled "Arama alanı", and three fields appear under it: **Etiketler** (one per line),
  **Yön** (Sağında / Altında), **Uzunluk (mm)**; plus **"Yalnızca şerit oku"** with **Boşluk (mm)**, and
  **"Renkli mürekkebi yok say"**.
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
   reach.
6. Coloured-ink removal is off by default.
7. A value that fails its shapes is flagged, never changed; a one-substitution fix is only a suggestion.
8. A grouping key that fails its shapes counts as unreadable: it never cuts on its own.
9. A template with label sections is saved as format version 2 so older versions refuse it.
10. Shapes are not part of the template revision (no re-read when shapes change).

## 11. Open questions for the owner

- **Q1 (note 4) Suffix removal in the stored value and file name.** Today equivalents apply only when comparing.
  Should the template also have "Kaldırılacak ekler" applied to the stored value (and so to the file name and
  index.xlsx)? Risk: a removed suffix is gone from the output; the raw reading would stay in the job.
- **Q2 (note 5) Eski and yeni ünvan.** With label sections, "Eski ünvanı" and "Yeni ünvanı" can be two variables.
  Which one names the file — always yeni, yeni if present else eski, or both? Should both be keys for grouping, or
  neither?
- **Q3 Sensitive areas.** Does "read only by placement" mean (a) the value must come only from the strip (this
  design), or also (b) the page text layer at export must not contain those areas (blank them in the searchable
  layer)? (b) is a privacy rule and changes export.
- **Q4 Owner identity (hüviyet).** Should a missing hüviyet on a Ltd. Şti. page be fine silently (today: optional),
  or should the template say "required unless Ünvan contains LTD"? The second needs a conditional rule the code does
  not have.
- **Q5 Label lists.** Do you want to type the label variants per template (this design), or keep a shared list per
  field name across templates? A shared list is convenient but is a second place where field knowledge lives.
- **Q6 Research depth.** This draft's §2 is from known practice. Do you want a short trial on a few real scans
  (kept in `data/`, never committed) before building, to measure label hits and strip accuracy?
