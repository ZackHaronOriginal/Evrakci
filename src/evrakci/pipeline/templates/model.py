"""Templates: user-named variables, each read from one or more boxes (sections).

The code knows no fields, types or document kinds. Everything here is made by the user.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import unicodedata
import uuid
from dataclasses import dataclass, field

TEMPLATE_FORMAT = "evrakci-sablon"
TEMPLATE_FORMAT_VERSION = 1  # written when no section has an anchor
TEMPLATE_FORMAT_VERSION_LABELS = 2  # written when some section has an anchor
DEFAULT_GAP_MM = 8.0
DEFAULT_MIN_CONFIDENCE = 0.70
MAX_SAVED_FILTERS = 20
DEFAULT_GROUP_TOLERANCE = 1
MAX_GROUP_TOLERANCE = 5

_PLACEHOLDER = re.compile(r"\{([^{}]*)\}")


class TemplateError(ValueError):
    """A mistake in a template. The message is shown to staff (Turkish)."""


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _has_hidden_characters(text: str) -> bool:
    """Control, format, private-use or unassigned characters (Unicode category C*)."""
    return any(unicodedata.category(c).startswith("C") for c in text)


def turkish_upper(text: str) -> str:
    return text.replace("i", "İ").replace("ı", "I").upper()


def validate_name(name: str) -> str:
    if not isinstance(name, str):
        raise TemplateError("Değişken adı metin olmalı.")
    cleaned = _nfc(name).strip()
    if not cleaned:
        raise TemplateError("Değişken adı boş olamaz.")
    if "{" in cleaned or "}" in cleaned:
        raise TemplateError(f"Değişken adında {{ veya }} olamaz: {cleaned}")
    if _has_hidden_characters(cleaned):
        raise TemplateError("Değişken adında görünmeyen veya özel karakter var. Adı yeniden yazın.")
    return cleaned


def pattern_names(pattern: str) -> list[str]:
    """Variable names used in a file-name pattern, in order."""
    pattern = _nfc(pattern)
    names = _PLACEHOLDER.findall(pattern)
    if "{" in _PLACEHOLDER.sub("", pattern) or "}" in _PLACEHOLDER.sub("", pattern):
        raise TemplateError(f"Dosya adı kalıbında eşleşmeyen süslü parantez: {pattern}")
    return names


@dataclass(frozen=True)
class Anchor:
    """A label section's placement: find one of `labels` (plus the shared list named `shared`)
    inside the section's search area, then read `range_mm` measured from the label (x from its
    right edge, y from the top of its line; negative values allowed)."""

    labels: list[str]
    shared: str | None
    range_mm: tuple[float, float, float, float]
    strip: bool = False  # read only a pixel strip along the label's line
    gap_mm: float = DEFAULT_GAP_MM  # a blank run wider than this ends the value

    def __post_init__(self) -> None:
        if not isinstance(self.labels, (list, tuple)):
            raise TemplateError("Etiketler bir liste olmalı.")
        labels = []
        for label in self.labels:
            if not isinstance(label, str):
                raise TemplateError(f"Etiket metin olmalı: {label!r}")
            cleaned = _nfc(label).strip()
            if not cleaned:
                raise TemplateError("Etiket boş olamaz.")
            if _has_hidden_characters(cleaned):
                raise TemplateError(
                    "Etikette görünmeyen veya özel karakter var, etiketi yeniden yazın.")
            labels.append(cleaned)
        if self.shared is not None:
            if not isinstance(self.shared, str) or not self.shared.strip():
                raise TemplateError("Ortak etiket listesinin adı boş olamaz.")
            object.__setattr__(self, "shared", _nfc(self.shared).strip())
        if not labels and self.shared is None:
            raise TemplateError("Etiket bölümünde en az bir etiket ya da ortak liste olmalı.")
        object.__setattr__(self, "labels", labels)
        rng = self.range_mm
        if (
            not isinstance(rng, (tuple, list)) or len(rng) != 4
            or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in rng)
            or not all(math.isfinite(v) for v in rng)
            or not (rng[0] < rng[2] and rng[1] < rng[3])
        ):
            raise TemplateError(f"Geçersiz değer aralığı: {rng!r}")
        object.__setattr__(self, "range_mm", tuple(rng))
        if not isinstance(self.strip, bool):
            raise TemplateError("Şerit true veya false olmalı.")
        if (
            isinstance(self.gap_mm, bool) or not isinstance(self.gap_mm, (int, float))
            or not math.isfinite(self.gap_mm) or self.gap_mm <= 0
        ):
            raise TemplateError("Boşluk sınırı sıfırdan büyük bir sayı olmalı.")
        if self.strip and rng[0] < 0 and rng[1] > 0:
            raise TemplateError(
                "Şerit etiketin satırı boyunca okur: aralık etiketin altında olmamalı.")

    def to_dict(self) -> dict:
        data: dict = {"labels": list(self.labels)}
        if self.shared is not None:
            data["shared"] = self.shared
        data["range_mm"] = list(self.range_mm)
        if self.strip:
            data["strip"] = True
        if self.gap_mm != DEFAULT_GAP_MM:
            data["gap_mm"] = self.gap_mm
        return data

    @classmethod
    def from_dict(cls, data: object) -> Anchor:
        if not isinstance(data, dict):
            raise TemplateError("Şablon dosyası bozuk: etiket ayarı bir nesne olmalı.")
        labels = data.get("labels", [])
        if not isinstance(labels, list):
            raise TemplateError("Şablon dosyası bozuk: etiketler bir liste olmalı.")
        rng = data["range_mm"]
        if not isinstance(rng, list):
            raise TemplateError(f"Geçersiz değer aralığı: {rng!r}")
        return cls(labels, data.get("shared"), tuple(rng), data.get("strip", False),
                   data.get("gap_mm", DEFAULT_GAP_MM))


@dataclass(frozen=True)
class Section:
    """Where to read a variable: a page of the document and a box in millimetres."""

    page: int  # 1, 2, ... from the first page; -1 is the last page
    box_mm: tuple[float, float, float, float]  # x0, y0, x1, y1 from the top-left
    example: str | None = None  # the example document it was drawn on
    anchor: Anchor | None = None  # a label section: box_mm is then the label's search area
    sensitive: bool = False  # label section only: its area is kept out of the text layer

    def __post_init__(self) -> None:
        if self.anchor is not None and not isinstance(self.anchor, Anchor):
            raise TemplateError(f"Geçersiz etiket ayarı: {self.anchor!r}")
        if not isinstance(self.sensitive, bool):
            raise TemplateError("Hassas alan true veya false olmalı.")
        if self.sensitive and self.anchor is None:
            raise TemplateError("Hassas alan yalnızca etiket bölümünde işaretlenebilir.")
        if not isinstance(self.page, int) or isinstance(self.page, bool):
            raise TemplateError(f"Sayfa bir tam sayı olmalı: {self.page!r}")
        if self.page == 0:
            raise TemplateError("Sayfa 0 olamaz: 1 ilk sayfa, -1 son sayfadır.")
        box = self.box_mm
        if (
            not isinstance(box, (tuple, list)) or len(box) != 4
            or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in box)
        ):
            raise TemplateError(f"Geçersiz kutu: {box!r}")
        if self.example is not None and not isinstance(self.example, str):
            raise TemplateError(f"Örnek belge adı metin olmalı: {self.example!r}")
        finite = all(math.isfinite(v) for v in box)
        # Past the top or left edge is clipped, like past the right or bottom edge.
        x0, y0, x1, y1 = max(0.0, box[0]), max(0.0, box[1]), box[2], box[3]
        if not finite or not (x0 < x1 and y0 < y1):
            raise TemplateError(f"Geçersiz kutu: {list(box)}")
        object.__setattr__(self, "box_mm", (x0, y0, x1, y1) if min(box) < 0 else tuple(box))


@dataclass(frozen=True)
class SavedFilter:
    """A named selection kept with the template: `kind` and `params` are a select.Criterion
    (`Criterion.to_dict()`); the template never interprets either. The settings are fixed: to
    change one, delete the filter and save it again."""

    name: str
    kind: str
    params: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "name", validate_filter_name(self.name))
        if not isinstance(self.kind, str) or not self.kind.strip():
            raise TemplateError("Şablon dosyası bozuk: ölçüt türü metin olmalı.")
        if not isinstance(self.params, dict):
            raise TemplateError("Şablon dosyası bozuk: ölçüt ayarları bir nesne olmalı.")
        try:
            json.dumps(self.params, allow_nan=False)
        except (TypeError, ValueError):
            raise TemplateError("Şablon dosyası bozuk: ölçüt ayarları geçersiz.") from None

    def to_dict(self) -> dict:
        return {"name": self.name, "kind": self.kind, "params": dict(self.params)}


def validate_filter_name(name: str) -> str:
    """A saved filter's name: NFC, trimmed, not empty, no hidden characters."""
    if not isinstance(name, str):
        raise TemplateError("Filtre adı metin olmalı.")
    cleaned = _nfc(name).strip()
    if not cleaned:
        raise TemplateError("Filtre adı boş olamaz.")
    if _has_hidden_characters(cleaned):
        raise TemplateError("Filtre adında görünmeyen veya özel karakter var. Adı yeniden yazın.")
    return cleaned


def new_key() -> str:
    return uuid.uuid4().hex[:8]


def stable_key(name: str) -> str:
    """A key for variables saved before keys existed: the same name gives the same key."""
    return hashlib.sha1(name.encode("utf-8")).hexdigest()[:8]


@dataclass
class Variable:
    name: str
    sections: list[Section] = field(default_factory=list)
    required: bool = False
    key: str = field(default_factory=new_key)  # permanent; renaming changes only the name
    group_key: bool = False  # a different value on a page starts a new document
    shapes: list[str] = field(default_factory=list)  # masks the value must match (empty: none)
    strip_suffixes: bool = False  # remove the template's listed suffixes from the stored value
    firm_name: bool = False  # "Firma adı": names a firm; places and links pages by name
    # grouping compares only this many first letters and digits of the value (0: all of it);
    # a Mersis No names the firm in its first 11 digits, its branch in the rest
    compare_chars: int = 0


_BOTH_ROLES = "Bir değişken hem gruplama anahtarı hem firma adı olamaz."


@dataclass
class Template:
    id: str
    name: str
    variables: list[Variable] = field(default_factory=list)
    filename_pattern: str = ""
    min_confidence: float = DEFAULT_MIN_CONFIDENCE
    keywords: list[str] = field(default_factory=list)  # reserved for template guessing later
    saved_filters: list[SavedFilter] = field(default_factory=list)  # chips of Kontrol (I-07)
    # (find, replace) pairs applied before two values are compared, never to the stored value
    equivalents: list[tuple[str, str]] = field(default_factory=list)
    group_tolerance: int = DEFAULT_GROUP_TOLERANCE  # characters two key values may differ by
    strip_suffixes: list[str] = field(default_factory=list)  # "Kaldırılacak ekler"
    # False: last saved by a version that measured a scan by its dpi tag alone, so boxes drawn
    # on a scan with a wrong tag may sit off; Şablonlar asks for a look and "Şablonu kaydet"
    paper_checked: bool = True

    def variable(self, name: str) -> Variable:
        name = _nfc(name).strip()
        for variable in self.variables:
            if variable.name == name:
                return variable
        raise TemplateError(f"Değişken yok: {name}")

    def names_by_key(self) -> dict[str, str]:
        return {v.key: v.name for v in self.variables}

    def _has(self, name: str) -> bool:
        return any(v.name == name for v in self.variables)

    def add_variable(self, name: str, required: bool = False, key: str | None = None) -> Variable:
        name = validate_name(name)
        if self._has(name):
            raise TemplateError(f"Bu adla bir değişken zaten var: {name}")
        variable = Variable(name, required=required, key=key or new_key())
        self.variables.append(variable)
        return variable

    def remove_variable(self, name: str) -> None:
        variable = self.variable(name)
        self.variables.remove(variable)
        # Separators left around the gap are tidied when file names are built.
        self.filename_pattern = self.filename_pattern.replace(f"{{{variable.name}}}", "")

    def rename_variable(self, old: str, new: str) -> None:
        variable = self.variable(old)
        old, new = variable.name, validate_name(new)
        if new != old and self._has(new):
            raise TemplateError(f"Bu adla bir değişken zaten var: {new}")
        variable.name = new
        self.filename_pattern = self.filename_pattern.replace(f"{{{old}}}", f"{{{new}}}")

    def set_required(self, name: str, required: bool) -> None:
        self.variable(name).required = required

    def add_section(self, name: str, section: Section) -> None:
        self.variable(name).sections.append(section)

    def _section_index(self, name: str, index: int) -> list[Section]:
        sections = self.variable(name).sections
        if not 0 <= index < len(sections):
            raise TemplateError(f"Bölüm yok: {name} için {index + 1}. bölüm")
        return sections

    def remove_section(self, name: str, index: int) -> None:
        del self._section_index(name, index)[index]

    def move_section(self, name: str, index: int, new_index: int) -> None:
        sections = self._section_index(name, index)
        if not 0 <= new_index < len(sections):
            raise TemplateError(f"Geçersiz sıra: {new_index + 1}")
        sections.insert(new_index, sections.pop(index))

    def set_pattern(self, pattern: str) -> None:
        if not isinstance(pattern, str):
            raise TemplateError("Dosya adı kalıbı metin olmalı.")
        names = pattern_names(pattern)
        if any(not n for n in names):
            raise TemplateError("Kalıpta boş değişken adı var: {}")
        spaced = [n for n in names if n != n.strip()]
        if spaced:
            raise TemplateError(
                f"Süslü parantez içinde baştaki/sondaki boşluk olmamalı: {{{spaced[0]}}}")
        if _has_hidden_characters(_nfc(pattern)):
            raise TemplateError("Dosya adı kalıbında görünmeyen veya özel karakter var.")
        unknown = [n for n in names if not self._has(n)]
        if unknown:
            raise TemplateError(f"Kalıpta bilinmeyen değişken: {', '.join(unknown)}")
        self.filename_pattern = _nfc(pattern)

    def saved_filter(self, name: str) -> SavedFilter:
        name = _nfc(name).strip()
        for item in self.saved_filters:
            if item.name == name:
                return item
        raise TemplateError(f"Filtre yok: {name}")

    def add_saved_filter(self, name: str, kind: str, params: dict | None = None) -> SavedFilter:
        item = SavedFilter(name, kind, dict(params) if isinstance(params, dict) else
                           ({} if params is None else params))
        if any(existing.name.casefold() == item.name.casefold()
               for existing in self.saved_filters):
            raise TemplateError(f"Bu adla bir filtre zaten var: {item.name}")
        if len(self.saved_filters) >= MAX_SAVED_FILTERS:
            raise TemplateError(f"En çok {MAX_SAVED_FILTERS} kayıtlı filtre olabilir.")
        self.saved_filters.append(item)
        return item

    def remove_saved_filter(self, name: str) -> None:
        self.saved_filters.remove(self.saved_filter(name))

    def rename_saved_filter(self, old: str, new: str) -> None:
        item = self.saved_filter(old)
        new = validate_filter_name(new)
        if new.casefold() != item.name.casefold() and any(
                other.name.casefold() == new.casefold() for other in self.saved_filters):
            raise TemplateError(f"Bu adla bir filtre zaten var: {new}")
        index = self.saved_filters.index(item)
        self.saved_filters[index] = SavedFilter(new, item.kind, dict(item.params))

    def add_shape(self, name: str, mask: str) -> None:
        from evrakci.pipeline.templates.shapes import compile_shape
        variable = self.variable(name)
        compile_shape(mask)
        mask = mask.strip()
        if mask in variable.shapes:
            raise TemplateError(f"Bu biçim zaten var: {mask}")
        variable.shapes.append(mask)

    def remove_shape(self, name: str, index: int) -> None:
        shapes = self.variable(name).shapes
        if not 0 <= index < len(shapes):
            raise TemplateError(f"Biçim yok: {name} için {index + 1}. biçim")
        del shapes[index]

    def set_group_key(self, name: str, on: bool) -> None:
        variable = self.variable(name)
        if on and variable.firm_name:
            raise TemplateError(_BOTH_ROLES)
        variable.group_key = bool(on)

    def group_keys(self) -> list[Variable]:
        return [v for v in self.variables if v.group_key]

    def set_firm_name(self, name: str, on: bool) -> None:
        variable = self.variable(name)
        if on and variable.group_key:
            raise TemplateError(_BOTH_ROLES)
        variable.firm_name = bool(on)

    def set_compare_chars(self, name: str, count: int) -> None:
        if not isinstance(count, int) or isinstance(count, bool) or not 0 <= count <= 999:
            raise TemplateError("Karşılaştırılacak karakter sayısı 0 ile 999 arasında olmalı.")
        self.variable(name).compare_chars = count

    def firm_names(self) -> list[Variable]:
        return [v for v in self.variables if v.firm_name]

    def add_equivalent(self, find: str, replace: str) -> None:
        if not isinstance(find, str) or not isinstance(replace, str):
            raise TemplateError("Eşdeğer ifade metin olmalı.")
        find, replace = _nfc(find).strip(), _nfc(replace).strip()
        if not find:
            raise TemplateError("Aranacak ifade boş olamaz.")
        if any(turkish_upper(find) == turkish_upper(old) for old, _ in self.equivalents):
            raise TemplateError(f"Bu ifade için bir eşdeğer zaten var: {find}")
        self.equivalents.append((find, replace))

    def remove_equivalent(self, index: int) -> None:
        if not 0 <= index < len(self.equivalents):
            raise TemplateError(f"Eşdeğer ifade yok: {index + 1}. sıra")
        del self.equivalents[index]

    def add_suffix(self, suffix: str) -> None:
        if not isinstance(suffix, str):
            raise TemplateError("Ek metin olmalı.")
        suffix = _nfc(suffix).strip()
        if not suffix:
            raise TemplateError("Kaldırılacak ek boş olamaz.")
        if any(turkish_upper(suffix) == turkish_upper(old) for old in self.strip_suffixes):
            raise TemplateError(f"Bu ek zaten var: {suffix}")
        self.strip_suffixes.append(suffix)

    def remove_suffix(self, index: int) -> None:
        if not 0 <= index < len(self.strip_suffixes):
            raise TemplateError(f"Ek yok: {index + 1}. sıra")
        del self.strip_suffixes[index]

    def set_strip_suffixes(self, name: str, on: bool) -> None:
        self.variable(name).strip_suffixes = bool(on)

    def set_group_tolerance(self, value: int) -> None:
        if (isinstance(value, bool) or not isinstance(value, int)
                or not 0 <= value <= MAX_GROUP_TOLERANCE):
            raise TemplateError(f"Benzerlik payı 0 ile {MAX_GROUP_TOLERANCE} arasında "
                                "bir tam sayı olmalı.")
        self.group_tolerance = value

    def set_min_confidence(self, value: float) -> None:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TemplateError("Güven eşiği bir sayı olmalı (örn. 0.7).")
        if math.isnan(value) or not 0 < value <= 1:
            raise TemplateError("Güven eşiği 0 ile 1 arasında olmalı (örn. 0.7).")
        self.min_confidence = value


def _section_content(section: Section, lists=None) -> list:
    """What a section contributes to the revision. A box section stays as it always was; the
    anchor is added only when there is one. `sensitive` changes nothing that is read. With
    `lists` (a label list store or a name -> list mapping) the shared list's variants are
    added, so changing the list changes the revision of the templates that use it."""
    content = [section.page, list(section.box_mm)]
    anchor = section.anchor
    if anchor is not None:
        content.append([list(anchor.labels), anchor.shared, list(anchor.range_mm),
                        anchor.strip, float(anchor.gap_mm)])
        if lists is not None and anchor.shared is not None:
            shared = lists.get(anchor.shared)
            content[-1].append(sorted(shared.variants) if shared is not None else None)
    return content


def template_revision(template: Template, lists=None) -> str:
    """Changes whenever what is read changes: boxes, pages, their order, the threshold,
    the suffix list and which variables use it.

    The name, the file-name pattern and required marks do not change what is read.
    `lists` (optional) resolves shared label lists; without it only their name counts.
    """
    content = [
        template.min_confidence,
        [[v.key, [_section_content(s, lists) for s in v.sections]] for v in template.variables],
    ]
    if template.strip_suffixes:  # unused, the revision stays as it was
        content.append([list(template.strip_suffixes),
                        [v.key for v in template.variables if v.strip_suffixes]])
    return hashlib.sha1(json.dumps(content).encode("utf-8")).hexdigest()[:12]


def _section_to_dict(section: Section) -> dict:
    data = {"page": section.page, "box_mm": list(section.box_mm), "example": section.example}
    if section.anchor is not None:
        data["anchor"] = section.anchor.to_dict()
    if section.sensitive:
        data["sensitive"] = True
    return data


def template_to_dict(template: Template) -> dict:
    labelled = any(s.anchor is not None for v in template.variables for s in v.sections)
    data = {
        "format": TEMPLATE_FORMAT,
        "version": TEMPLATE_FORMAT_VERSION_LABELS if labelled else TEMPLATE_FORMAT_VERSION,
        "id": template.id,
        "name": template.name,
        "filename_pattern": template.filename_pattern,
        "min_confidence": template.min_confidence,
        "keywords": list(template.keywords),
        "saved_filters": [item.to_dict() for item in template.saved_filters],
        "variables": [
            {
                "key": v.key,
                "name": v.name,
                "required": v.required,
                **({"group_key": True} if v.group_key else {}),
                **({"firm_name": True} if v.firm_name else {}),
                **({"compare_chars": v.compare_chars} if v.compare_chars else {}),
                **({"shapes": list(v.shapes)} if v.shapes else {}),
                **({"strip_suffixes": True} if v.strip_suffixes else {}),
                "sections": [_section_to_dict(s) for s in v.sections],
            }
            for v in template.variables
        ],
    }
    if template.equivalents:
        data["equivalents"] = [list(pair) for pair in template.equivalents]
    if template.strip_suffixes:
        data["strip_suffixes"] = list(template.strip_suffixes)
    if template.group_tolerance != DEFAULT_GROUP_TOLERANCE:
        data["group_tolerance"] = template.group_tolerance
    if template.paper_checked:
        data["paper_checked"] = True
    return data


PAPER_CHECK_NOTE = (
    "Bu şablon, taramalar gerçek kâğıt boyutuyla ölçülmeden önce kaydedildi: dpi etiketi yanlış "
    "bir taramada çizilen kutular kaymış olabilir. Kutuları bir örnekte kontrol edip Şablonu "
    "kaydet'e basın.")


def needs_paper_check(template: Template) -> bool:
    """A template saved before scans were measured at their real paper size, with boxes."""
    return not template.paper_checked and any(v.sections for v in template.variables)


def template_from_dict(data: dict) -> Template:
    if not isinstance(data, dict):
        raise TemplateError("Bu dosya bir Evrakçı şablonu değil.")
    version = data.get("version")
    if (data.get("format") != TEMPLATE_FORMAT or isinstance(version, bool)
            or not isinstance(version, int) or version < TEMPLATE_FORMAT_VERSION):
        raise TemplateError("Bu dosya bir Evrakçı şablonu değil veya sürümü desteklenmiyor.")
    if version > TEMPLATE_FORMAT_VERSION_LABELS:
        raise TemplateError("Bu şablon daha yeni bir Evrakçı ile yapılmış.")
    def text(value, what: str) -> str:
        if not isinstance(value, str):
            raise TemplateError(f"Şablon dosyası bozuk: {what} metin olmalı.")
        return value

    def items(value, what: str) -> list:
        if not isinstance(value, list):
            raise TemplateError(f"Şablon dosyası bozuk: {what} bir liste olmalı.")
        return value

    try:
        name = _nfc(text(data["name"], "ad")).strip()
        if not name:
            raise TemplateError("Şablon adı boş olamaz.")
        # Everything goes through the same checks as the editor.
        template = Template(
            id=text(data["id"], "numara"), name=name,
            keywords=[text(k, "anahtar kelime") for k in items(data.get("keywords", []),
                                                                 "anahtar kelimeler")],
        )
        template.set_min_confidence(data.get("min_confidence", DEFAULT_MIN_CONFIDENCE))
        paper_checked = data.get("paper_checked", False)
        if not isinstance(paper_checked, bool):
            raise TemplateError("Şablon dosyası bozuk: kâğıt boyutu true veya false olmalı.")
        template.paper_checked = paper_checked
        for item in items(data["variables"], "değişkenler"):
            if not isinstance(item, dict):
                raise TemplateError("Şablon dosyası bozuk: değişken bir nesne olmalı.")
            required = item.get("required", False)
            if not isinstance(required, bool):
                raise TemplateError("Şablon dosyası bozuk: zorunlu true veya false olmalı.")
            key = item.get("key") or stable_key(validate_name(item["name"]))
            variable = template.add_variable(item["name"], required, key=text(key, "anahtar"))
            group_key = item.get("group_key", False)
            if not isinstance(group_key, bool):
                raise TemplateError(
                    "Şablon dosyası bozuk: gruplama anahtarı true veya false olmalı.")
            variable.group_key = group_key
            firm_name = item.get("firm_name", False)
            if not isinstance(firm_name, bool):
                raise TemplateError("Şablon dosyası bozuk: firma adı true veya false olmalı.")
            if firm_name and group_key:
                raise TemplateError(_BOTH_ROLES)
            variable.firm_name = firm_name
            template.set_compare_chars(variable.name, item.get("compare_chars", 0))
            strip = item.get("strip_suffixes", False)
            if not isinstance(strip, bool):
                raise TemplateError(
                    "Şablon dosyası bozuk: ekleri kaldır true veya false olmalı.")
            variable.strip_suffixes = strip
            for mask in items(item.get("shapes", []), "biçimler"):
                template.add_shape(variable.name, text(mask, "biçim"))
            for s in items(item.get("sections", []), "bölümler"):
                if not isinstance(s, dict):
                    raise TemplateError("Şablon dosyası bozuk: bölüm bir nesne olmalı.")
                box = s["box_mm"]
                if not isinstance(box, list):
                    raise TemplateError(f"Geçersiz kutu: {box!r}")
                anchor = s.get("anchor")
                variable.sections.append(Section(
                    s["page"], tuple(box), s.get("example"),
                    Anchor.from_dict(anchor) if anchor is not None else None,
                    s.get("sensitive", False)))
        if len({v.key for v in template.variables}) != len(template.variables):
            raise TemplateError("Şablonda aynı anahtarlı iki değişken var.")
        template.set_pattern(data.get("filename_pattern", ""))
        for item in items(data.get("saved_filters", []), "kayıtlı filtreler"):
            if not isinstance(item, dict):
                raise TemplateError("Şablon dosyası bozuk: kayıtlı filtre bir nesne olmalı.")
            template.add_saved_filter(text(item["name"], "kayıtlı filtre adı"),
                                      text(item["kind"], "ölçüt türü"), item.get("params", {}))
        for pair in items(data.get("equivalents", []), "eşdeğer ifadeler"):
            if not isinstance(pair, list) or len(pair) != 2:
                raise TemplateError("Şablon dosyası bozuk: eşdeğer ifade [aranan, yerine] olmalı.")
            template.add_equivalent(text(pair[0], "eşdeğer ifade"), text(pair[1], "eşdeğer ifade"))
        for suffix in items(data.get("strip_suffixes", []), "kaldırılacak ekler"):
            template.add_suffix(text(suffix, "ek"))
        template.set_group_tolerance(data.get("group_tolerance", DEFAULT_GROUP_TOLERANCE))
    except (KeyError, TypeError) as error:
        raise TemplateError(f"Şablon dosyası eksik veya bozuk ({error}).") from error
    return template
