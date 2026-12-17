# Task 11 report: window options for label reading (Şablonlar, Gruplama…)

Status: done. Commit: see `git log` ("feat: label reading options in Şablonlar").

## What was built
- Inspector (ui/sablon_inspector.py + new ui/sablon_label_card.py):
  - "Firma adı" check box next to "Gruplama anahtarı" (model refuses both; the box goes back and the
    model's Turkish sentence is shown; same fix applied to "Gruplama anahtarı").
  - "Etikete göre bul" check box (box mode). On: geometry caption becomes "Arama alanı: ...", and a card
    "Etikete göre okuma" shows Etiketler (one per line, committed on leaving the field), Ortak liste +
    Düzenle…, Okunacak aralık (mm) (four fields, may be negative) with Sağında / Altında, Yalnızca şerit
    oku + Boşluk (mm), Hassas alan (per section). Turned on with no label the template is untouched
    (the model refuses an anchor with no label); the first typed label (or list) creates the anchor.
  - "Biçimler…" button in the inspector's top row opens a dialog (list, Ekle / Kaldır, hint "# rakam, @
    harf, + bir ya da daha çok", spec section 7). A card there made the inspector scroll at 1366 x 768
    (tests/ui/test_card_scroll.py), so it follows the "Gruplama…" pattern.
- Gruplama… dialog: "Kaldırılacak ekler" list with Ekle / Kaldır, and "Ekleri kaldır": one check box
  per variable (same reason: no height left in the inspector).
- ui/sablon_label_list_dialog.py: shared list dialog (variants, Ekle/Kaldır; a name + Tür + Oluştur form
  when no list is chosen, and the new list is then set on the section).
- Canvas: `Overlay` / `OverlayItem`: after a read ("Dene", live or Ctrl+T) the found label is outlined
  and the value range (or strip) drawn; a missing label shows its problem text under the search area.
- Live reads: `read_examples(..., findings=)` collects `LabelFinding`s; `LabelFinding.label` (pixel box
  of the matched label) added to pipeline/templates/read.py.
- Sağında / Altında: new `locate.quick_range(kind, search_mm, label_px=None, ...)` bases the preset on the
  found label's measured box; without a measurement it assumes the label at the search area's left edge
  (4 mm / 22 mm). The CLI `sablon etiket --sag/--alt` now calls the same helper (no page to measure, so
  its output is unchanged); LINE_HEIGHT_MM / LABEL_WIDTH_MM moved to locate.py.
- Screen logic in new ui/sablon_labels.py (mixin): every change is one `_edit` (saved, one undo step;
  range / gap edits merge within a second like box moves).

## Decisions and gaps
- Group gate (ui/kontrol_group.py, cli plan-olustur): spec 13.1 does NOT say "Firma adı" alone enables
  grouping (names never define or join firms on their own; the key is the exact identifier), so the gate
  stays "template has a group key". No change, no test.
- "Renkli mürekkebi yok say" is not built: spec section 14 ships this build without the ink filter.
- Dragging the range on the example page is not built (spec 7 says "can be dragged"); the range is
  drawn and edited through its four fields and the two quick buttons.
- No registry action was added (no access keys, no new tab); the shortcut audit tests are green with
  the same counts.
- Shared-list edits are store writes (like the CLI), not template undo steps; they restart the live read.
- Combo choice of a shared list = one undo step.

## Tests
tests/ui/test_sablon_labels.py (18), additions to tests/ui/test_grouping_window.py (5) and
tests/test_template_locate.py (1). See the final test summary in the hand-back.
