# OCR accuracy: what was tried, measured and kept

Date: 2026-12-18 · Branch: feat/ocr-accuracy

## Goal

Make whole-page OCR and template field reading as accurate as possible. Only keep a change
that measurably improves accuracy on generated pages (including small condensed lines)
without breaking tests.

## What the literature says

| Advice | Source | Status in Evrakçı before this work |
|---|---|---|
| Use 300 dpi; tell Tesseract the dpi | Tesseract docs, *Improving the quality of the output* (tesseract-ocr.github.io/tessdoc/ImproveQuality.html) | Already: pages render at 300 dpi, `--dpi 300` is passed |
| Text under ~10 px x-height reads poorly; scale it so the x-height is roughly 20–30 px | same page, "Rescaling" | **Missing** for field crops |
| Leave a white border around tightly cropped text | same page, "Borders" | **Missing**: template crops are often tight |
| Binarisation: Tesseract 5 offers Otsu (0, default), Leptonica adaptive Otsu (1) and Sauvola (2) through `thresholding_method` | same page, "Binarisation" | Default Otsu |
| Deskew, since line finding degrades on skewed pages | same page, "Rotation / Deskewing" | `prepare_region` exists (used by the compare tool) |
| Pick the page segmentation mode that fits the input | same page, "Page segmentation method" | psm 3 for pages, psm 6 for fields |
| `tessdata_best` models are more accurate than `tessdata_fast` | Tesseract docs, *Traineddata Files* (tesseract-ocr.github.io/tessdoc/Data-Files.html) | Already: the app uses `tessdata_best/tur` when present |

## How it was measured

A scratch benchmark (not committed) built two sets, then degraded them the way a scan does:
slight rotation, noise, a 0.5–0.7 px blur and JPEG at quality 70.

- **Whole pages**: three `synthetic.make_pages` pages, three form pages with label/value
  lines, and four form pages whose lines are 14–22 px tall and squeezed to 55–80 % width.
  The score is word hits (right text, right place) plus whether `find_label` finds each label.
- **Field crops** (what template reading sends to `read_region`): one value line per crop
  with Turkish letters, IBANs, amounts and dates. Normal crops have 28–60 px lines; small
  crops have 8–16 px lines squeezed to 60–85 % width. Margins are 1, 3 or 8 px. The score
  is exact match and CER (`metrics.cer`).

Candidates were tuned on one seed set, and the final pick was checked on a **separate,
unseen** set (seeds 5000+ and 7000+). Runs were one after another, one Tesseract thread.

## Results

### Whole pages (`read_page`, tessdata_best)

Word hit rate on the normal / form / small-form pages, labels found out of 28, seconds per page:

| Candidate | Normal | Form | Small form | Labels | s/page |
|---|---|---|---|---|---|
| **psm 3, Otsu (current)** | 0.975 | 1.000 | 0.985 | 28/28 | 2.1 |
| psm 3, Sauvola (`thresholding_method=2`) | 0.963 | 1.000 | 0.992 | 28/28 | 2.4 |
| psm 3, adaptive Otsu (`thresholding_method=1`) | 0.136 | 0.437 | 0.333 | 18/28 | 19.3 |
| psm 11 (sparse text) | 0.975 | 1.000 | 0.977 | 28/28 | 2.2 |
| psm 4 (one column) | 0.975 | 1.000 | 0.985 | 28/28 | 2.2 |
| psm 3, page ×1.5 | 0.951 | 1.000 | 1.000 | 28/28 | 4.4 |
| psm 3, page ×2 | 0.963 | 1.000 | 0.977 | 27/28 | 6.5 |

No candidate beats the current setting on every set. Sauvola and ×1.5 trade normal-page
words for small-line words and cost more time. Adaptive Otsu collapses on these pages.
**Nothing changed for whole pages.** Small lines on the page are already handled by the
band fallback in label reading (fix/label-small-text). That fallback reads each small band
at its own size, because upscaling squeezed bands there made Tesseract read
"Firmaa Uruamnı".

### Field crops (`read_region`, tuning set, tessdata_best)

Normal = 24 crops, small = 36 crops.

| Candidate | Normal exact | Normal CER | Small exact | Small CER |
|---|---|---|---|---|
| **psm 6 as is (before)** | 22/24 | 0.006 | 23/36 | 0.162 |
| psm 7 (single line) | 22/24 | 0.006 | 23/36 | 0.162 |
| psm 6 + 20 px white border | 24/24 | 0.000 | 21/36 | 0.175 |
| border + Sauvola | 24/24 | 0.000 | 22/36 | 0.148 |
| border + `prepare_region` (deskew + Otsu) | 24/24 | 0.000 | 17/36 | 0.312 |
| border + whole crop ×2 | 24/24 | 0.000 | 30/36 | 0.070 |
| border + whole crop ×3 | 22/24 | 0.005 | 32/36 | 0.055 |
| border + lines fitted to 24 px | 24/24 | 0.000 | 31/36 | 0.057 |
| **border + lines fitted to 32 px (kept)** | 24/24 | 0.000 | 31/36 | 0.058 |
| border + lines fitted to 40 px | 23/24 | 0.002 | 31/36 | 0.059 |
| border + lines fitted to 48 px | 24/24 | 0.000 | 31/36 | 0.058 |

Scaling the whole crop by a fixed factor helps small text but hurts normal text (×3).
Fitting each crop's own line height helps small text and leaves normal text alone.

### Kept change, checked on the unseen set (40 normal, 60 small crops)

| Model | Before: normal | After: normal | Before: small | After: small |
|---|---|---|---|---|
| tessdata_best (app default) | 33/40, CER 0.027 | **40/40, CER 0.000** | 33/60, CER 0.258 | **40/60, CER 0.217** |
| system `tur` | 31/40, CER 0.023 | **39/40, CER 0.001** | 28/60, CER 0.269 | **40/60, CER 0.212** |
| tessdata_fast | 29/40, CER 0.052 | **40/40, CER 0.000** | 27/60, CER 0.300 | **37/60, CER 0.256** |

Wide template boxes (a 10–60 px line in a 1800 px wide crop, as a real field box often is),
40 crops, tessdata_best: **34/40, CER 0.019 before → 39/40, CER 0.001 after.**

Time per crop didn't change (about 0.11 s).

## What changed

`TesseractEngine.read_region` now sends `preprocess.fit_for_ocr(crop)` to Tesseract:

1. `line_height(crop)` finds the text lines by row projection after Otsu and takes the middle
   one. A row is text when its ink covers at least 1 % of the width **the text spans** (not of
   the crop: a short name in a wide box would otherwise lose its accent rows). Runs under 3 px
   are rules or specks, and runs under a third of the tallest are split-off accents or cedillas.
   The first version measured against the crop width. In the full suite it read the
   "Çağrı Ticaret" test box as a 9 px line, scaled it ×3.5 and lost the Ç. The wide-box set
   above was added to catch this case.
2. If that height is under `OCR_LINE_PX` (32 ink rows from capitals to descenders, roughly 16–20 px x-height; 24–48 measured the same), the crop is
   scaled up bicubically to reach it, at most ×4 (`OCR_MAX_SCALE`).
3. A 20 px white border (`OCR_BORDER`) is added.

`read_region` returns only text and confidence, so scaling needs no box mapping.
`read_page` and `read_block` (the label band fallback) are unchanged.

## Not changed, and why

- `thresholding_method` 1/2: no clear gain; adaptive Otsu was much worse and 9× slower.
- psm 11/4/7: same as or worse than psm 3 and psm 6.
- `prepare_region` before Tesseract: it hurt small crops (Otsu on blurred small text
  breaks letters apart). It stays available in the compare tool.
- Page upscaling: slower, and worse on normal pages.
- `tessdata_best` vs `fast`: already best by default; the table above shows best stays ahead.

## Limits

- The pages are generated. Real scans have stamps, colour backgrounds and handwriting,
  which this benchmark doesn't model.
- Lines under ~9 px stay hard: about a third of the small crops still miss an exact match.

## Real scans (follow-up, same day)

The owner reported template boxes coming back empty on a real batch: 286 one-page copier
scans. Only counts are recorded here. The files are confidential and stayed outside the
repository.

**What the scans are like:** 284 of the 286 store a ~300 dpi image tagged **96 dpi**, so
each page claims to be about 600–670 × 850–910 mm. A 300 dpi render made the text about
3× too large: lines around 100 px tall, and 72-megapixel pages. The other two are text PDFs
of a plausible size. The pages are dense photocopies, so any box clips the lines above and
below its value.

**Why boxes showed empty:** a value is shown empty when its confidence is under the
template minimum (0.70). It wasn't a crash, and the 20 px border and line fit from this
morning made no difference here. The old and new box reads gave the same results on these
pages. The low confidence came from two things:

1. Slivers of the neighbouring lines, cut by the box's top or bottom edge, read as junk at
   0.0–0.6. They pulled the average down and added junk characters.
2. Text 3× larger than Tesseract's preferred size.

**Changes:**

- `drop_cut_fragments`: in a box read, words cut by the **top or bottom** edge that are
  read under 0.70 are left out, as long as a word clear of both edges remains. Words at the
  left and right edges stay, since a tight box ends at its value on purpose.
- `render.OVERSAMPLED`: when a page is one scanned image and longer than 500 mm (A3 is
  420 mm), the render records how much it oversampled the scan. Tesseract then reads the
  page, box or band at the scan's own size (`at_scan_size`), and word boxes are mapped back,
  so millimetres and templates are unchanged.

**Measured on the real scans:**

| Path | Before | After |
|---|---|---|
| Plain boxes, 102 on 30 pages: word read | 83 | 92 |
| Plain boxes: shown empty (< 0.70) | 32 | 19 |
| Plain boxes: junk in the value | 21 | 6 |
| Whole page, 8 pages, words vs the scanner's text layer: recall / precision | 0.775 / 0.757 | 0.817 / 0.792 |
| Whole page: time for the 8 pages | 106 s | 52 s |
| Label mode, 11 pages: label found / value shown | 10 / 7 | 10 / 9 |
| Label mode: time | 91 s | 43 s |

The scanner's own text layer is poor on Turkish letters, so it serves only as a rough
reference. Labels for the label test came from a separate high-confidence read at another
resolution. Export OCR (OCRmyPDF) already reads at the image's own pixels and needed no
change. The generated-crop benchmark above reads the same with these changes.

## Paper size of wrongly tagged scans (2026-12-20)

Supersedes the `OVERSAMPLED` handling above for pages whose paper size can be told.
`papersize.paper_scale` looks at pages that claim to be longer than 310 mm (and are not A3)
and are one picture tagged under 150 dpi. It takes the first usual scan resolution that makes
the picture an A4 page, else 300 dpi. Rendering, page sizes, the scan profile and the OCR
compare tool use that size, so template millimetres are millimetres on paper. "Hassas alan"
boxes are converted back to the size the file states before the text layer is written.

Templates drawn on such scans before this change hold millimetres about three times too large
and must be drawn again.
