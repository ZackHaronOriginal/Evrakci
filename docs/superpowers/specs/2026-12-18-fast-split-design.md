# Fast split ("Hızlı bölme"): find the cuts without reading every page

Date: 2026-12-18. Status: built on `feat/fast-split` (local, not pushed). Extends
[content grouping](2026-12-16-content-grouping-design.md).

## 1. Problem

"Değere göre böl" OCRs every page of the range, then cuts where the firm's key (Sicil No and the
like) changes. OCR is the only slow step, about 1 to 3 s a page, so a 1,000-page batch takes most
of an hour. But in the chosen page order a document is **one unbroken run** of pages with the
same key: the key sequence is piecewise constant. Finding where a piecewise-constant sequence
changes is a search problem, not a scan, and it can be done without reading most pages.

Cost model: one **read** = one page OCR'd. Everything else (comparisons, bookkeeping) is free next
to it. N = pages in the range, D = documents (runs), L = a run's length.

## 2. Candidates, by reads (Big O)

| Method | Reads | Gets cheaper as runs get longer? | Notes |
|---|---|---|---|
| Full read (today) | N, Θ(N) | no | Reads every page. Catches anything, including a firm hidden inside another's run. |
| Fixed stride k, then binary search in each changed stride | N/k + D log k | partly | Needs k chosen up front: too big misses short documents, too small saves little. |
| Binary search per boundary over the whole rest | O(D log N) | no | Each cut costs log N even when the next cut is two pages away. Worse than a full read for short documents (1,985 reads for 1,000 pages of 5-page documents). |
| **Galloping (exponential) search + binary search** (chosen) | O(Σ log L) = O(D log(N/D)) | **yes** | From a run's first page probe 1, 2, 4, 8 … pages ahead until the key changes, then binary-search the last gap. A run of length L costs about 2 log₂ L reads, whatever N is. |
| Lower bound (any method) | log₂ C(N−1, D−1) ≈ D log₂(N/D) | | Finding D−1 cut positions among N−1 places needs that many yes/no answers (information-theoretic bound). Galloping matches it up to a constant factor. |
| Galloping + **length prediction** (chosen, on by default) | about 2 reads a document when documents are alike; never worse than about 2× galloping | yes | First probe where the run would end if as long as the previous one, then the page after it. A right guess pins the cut in 2 reads. |

Sources:

- J. L. Bentley, A. C.-C. Yao, *An almost optimal algorithm for unbounded searching*,
  Information Processing Letters 5(3), 82–87, 1976: the doubling (exponential) search for an
  unknown position, ≈ 2 log₂ L comparisons, and the near-optimal variants.
- F. K. Hwang, S. Lin, *A simple algorithm for merging two disjoint linearly ordered sets*,
  SIAM J. Computing 1(1), 31–39, 1972: galloping while merging, cost O(m log(n/m)), the same
  shape as D runs over N pages.
- E. D. Demaine, A. López-Ortiz, J. I. Munro, *Adaptive set intersections, unions, and
  differences*, SODA 2000: adaptive (instance-optimal) analysis; the cost follows the
  structure of the input (here: few, long runs), not its size.
- T. Peters, `listsort.txt` (CPython's Timsort): the same galloping idea used in practice when
  runs are long.

Why galloping for Zack's batches: many long runs that close easily. Its cost depends on how
long the runs are, not on N, so it gets cheaper the longer the documents are; plain binary
search per boundary does not, and a fixed stride needs a document length known in advance.
Prediction is added because documents of one kind tend to have alike lengths.

## 3. The algorithm (`pipeline/fastsplit.py`)

Per **segment** (the range cut at existing hard boundaries: QR separators, staff's cuts):

1. Read the run's first page; its key is the run's key.
2. **Predict:** read the page where the run would end if it were as long as the run before,
   then the page after. Same key, then a different one: the cut is pinned (2 reads).
3. **Gallop:** otherwise read 1, 2, 4, 8 … pages ahead while the key stays the same.
4. **Binary search** the last gap: the cut lies between two neighbouring read pages.
5. The cut page is the next run's first page (already read). Repeat.

The final grouping is still `propose_groups` over the pages read, so firms, "tekrar",
"karışık", the votes and the marks work as before. The search only decides **which pages to
read**.

### Guards

- **Max span ("Okunmadan geçilecek en çok sayfa", default 5).** At most this many pages in a
  row are left unread, and only between two read pages of the same key; a probe never jumps
  further. This bounds the one thing a search can miss: another firm's document wholly inside
  such a gap (firm X, Y, X: "tekrar"). A hidden document longer than the span is always found;
  one of at most that many pages may not be. 0 reads every page, as a full read.
- **Key-less pages.** A probe on a page without a usable key (cover, blank, unreadable,
  flagged or low confidence) reads up to `lookahead` (default 3) next pages for one with a key.
  The same key there closes the gap; otherwise the binary search finds the first page that is
  not the run's. Every key-less page that was probed is read, as a full read would have it.
- **Unreadable pages** count as key-less. They are stored as unreadable as today and are
  retried by the next run.
- **Doubtful keys never close a gap:** only trusted keys (unflagged, confident, of the right
  shape) are compared, and a gap is closed only on the same comparison key. The template's
  tolerance is left to the grouping: a near key (OCR noise, or another firm with a near
  number) is read around, so firm linking sees it as a full read would.
- **Hints.** A likely boundary (a new scanned file starts) is probed first in a binary search,
  on both of its sides. A hint only chooses where to read, never makes a cut, because several
  documents can share a file or a timestamp. Hints are ignored when more than a quarter of the
  positions carry one (one file per page tells nothing).
- **Full read stays.** Hızlı bölme is off by default; with it off nothing changes.
- **Resuming.** Pages read earlier with the same template revision cost nothing to probe
  again; a stopped run keeps what it read.

### Configurability

| Setting | Where | Default |
|---|---|---|
| Hızlı bölme on/off | Değere göre böl, `evrakci is plan-olustur --hizli` | off |
| Okunmadan geçilecek en çok sayfa (max span) | dialog, `--atlama N` | 5 |
| Anahtarsız sayfada ileri bak (lookahead) | dialog, `--ileri-bak N` | 3 |
| Dosya başlarına önce bak (hints) | dialog, `--ipucusuz` turns off | on |
| Uzunluk tahmini (prediction) | dialog, `--tahminsiz` turns off | on |
| Run key | the template's "Gruplama anahtarı" variables (Şablonlar) | as set |
| Page order | where pages are ordered, when a folder is loaded: Yükle "Klasör ekle", `--sirala` | oluşturma |
| Tie-break of equal order values | Yükle (second choice), `--esitlik` | dosya adı |

Page order is a property of the job (pages keep the order they were loaded in), so it is set
when the folder is loaded, not in the grouping dialog. Orders: creation time, modification
time, file name (natural), the PDF's own creation date (its metadata, where present), file
size. Tie-breaks: file name (natural), creation time, modification time, size.

## 4. Measured reads (generated batches, `tests/test_fastsplit.py`, script in the build notes)

| Batch | N | D | Full | Binary per boundary ≈ D log₂N | Lower bound log₂C(N−1,D−1) | Fast, span 5 | Fast, span 10 | Fast, span 30 | Fast, no limit |
|---|---|---|---|---|---|---|---|---|---|
| Long (10 docs × 100 p) | 1000 | 10 | 1000 | 91 | 72 | 210 | 149 | 126 | 31 |
| Short (200 docs × 5 p) | 1000 | 200 | 1000 | 1985 | 715 | 403 | 403 | 403 | 403 |
| One-page docs | 1000 | 1000 | 1000 | 9957 | 0 | 1000 | 1000 | 1000 | 1000 |
| Mixed (1–60 p) | 763 | 60 | 763 | 566 | 296 | 306 | 283 | 285 | 274 |
| Alike-ish (2–12 p) | 1041 | 150 | 1041 | 1495 | 612 | 659 | 621 | 621 | 621 |

Reading the table: with regular lengths prediction beats the general lower bound (that bound
assumes nothing about lengths). The max span costs reads on long runs (210 at span 5 against 31 unbounded): that
is the price of bounding the "tekrar" risk, and it is the knob to turn. One-page documents
cannot be split with fewer reads than pages: every page is its own run.

## 5. Risks and what to check

- A firm's document of at most "max span" pages lying wholly inside a closed gap is not seen.
  Raise the span for speed on batches that never interleave; lower it (0 = full read) for
  batches where one firm's short document can sit between two of another firm's pages.
- Ünvan votes come from fewer pages, so a document's voted name has less support.
- The pages not read carry no values; the plan lists them as `"skipped": true`, and applying
  it drops any older values they held, so they never vote later (Değerler inspector).
- Firm names vote over fewer pages: a name-only page next to a cut can, rarely, be placed
  differently than a full read would place it.
- Ordering by the PDF's own date opens every file; Yükle does it in a worker.

## 6. Owner decision: binary segmentation by default (2026-12-18)

The owner chose to trust the range rule fully: a firm's pages are one unbroken run in the
chosen order, so pages between two pages of the same firm belong to it. The default fast
split is now `bisect_runs` (binary segmentation, recursive binary search for change points):

- Read the first and last page with a key. Same firm: the whole range is that firm, nothing
  inside is read. Different: read the middle and search both halves the same way, until
  each cut lies between two neighbouring read pages. No `max_span`.
- The probes of one round (one per open range) are independent and read in parallel
  (`SplitOptions.workers`, taken from the computer's processors and free memory, see `pipeline/readers.py`; pages are rendered one
  at a time). While a round waits for its slowest page, free workers read the pages the search
  may ask for next (`runs._ReadAhead`): both half middles, and where most pages so far had no
  key also the next candidates. Such a reading counts only when the search asks for the page,
  so the pages used and the documents are the same as without it.
- A probe with no usable key is replaced by its nearest neighbours in the range, up to
  `lookahead`; with none, the whole range is read and the grouping places its pages.
- Pages are compared by the group key only (Sicil No); names are linked afterwards by the
  grouping, where every firm-name variable shares one node space, so an eski/yeni ünvan
  change never cuts by itself.

Reads on 286 pages (generated, `tests/test_fastsplit_bisect.py`): 1 firm 2, 2 firms ≤ 11,
3 firms ≤ 19, 20 firms ≤ 100, against 286 for a full read. The accepted risk: a firm hidden
wholly inside a range whose ends are one firm (X, Y, X) is not read. The step-by-step search
(section 3) stays available: "Aralık kuralına güven" off in the dialog, `--adim-adim` in the CLI.

## 7. Fewer pages to check: names in the text (2026-12-20)

On the real batch only a few pages carry a readable key, so most pages were marked as a guess.

- **Mentions** (`pipeline/mentions.py`): a firm name read for certain beside a label is looked
  for in the text of every page read in the same run: at least 20 letters, the first 10 exact,
  the whole at most 15 % off. A mention only looks a firm up, and counts only when the nearest
  page placed by a trusted value, before or after, has that firm. The text is not stored.
  Letters shorten names, so the first words (two or more, 10 letters or more) followed directly
  by the same legal form count too ("ALFA ÖRNEK LTD.ŞTİ."), unless that fits two different
  names. A firm's file often starts with such a cover letter, before any page with a key.
- **A name without a key** whose pages lie among the pages of exactly one firm is that firm (the
  run is unbroken). Otherwise it joins the one neighbour whose name starts alike, marked
  `benzer` once. With none, it is a firm of its own when the name is long (20 letters or more)
  and stands beside its label on two pages or more, with no other firm's page among them: it
  gets its own document, marked on the first page. This changes the older rule that a name
  without a key never makes a document, which put whole firms into their neighbour's. Any other
  such name (one page may be the other party of a contract) only marks its pages, once.
- **Keys of different kinds** (one group was read with the tax number, the other with the registry
  number) are one firm when the long name most of their pages show is the same, beside a label
  or in the text of two pages: the page that shows both keys is missing. One mention is not
  enough, as an invoice names its buyer; then the cut stays, marked.
- **Numbers of up to 6 digits are compared exactly**, whatever the tolerance: two firms' registry
  numbers are often one digit apart.
- **Two keys, one long name** (20 letters or more): one firm, usually a branch with its own
  registry number. Pages with the other number are marked `benzer`. This changes the older rule
  that names never join two firms with keys; it still holds for short names and for names that
  only stand in the text.
- **A key of another kind** (a bank's tax number on a slip) among one firm's pages makes no firm;
  the page is marked `benzer`.
- A label ending in a short word ("Sicil No") needs that word: headings with "Ticaret Sicili"
  passed for it.
