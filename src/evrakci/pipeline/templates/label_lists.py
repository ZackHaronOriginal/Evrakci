"""Shared label lists: named lists of label variants (e.g. every wording of one field's label)
that several templates can use. Kept in `etiket_listeleri.json` beside the templates; the code
ships none."""

from __future__ import annotations

import json
import os
import threading
import unicodedata
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from evrakci.pipeline.templates.keys import compare_key
from evrakci.pipeline.templates.model import Anchor, Template, TemplateError, turkish_upper

LISTS_FORMAT = "evrakci-etiket-listeleri"
LISTS_VERSION = 1
LISTS_FILE = "etiket_listeleri.json"
MAX_NAME = 100


def _name(text: object) -> str:
    if not isinstance(text, str):
        raise TemplateError("Liste adı metin olmalı.")
    text = unicodedata.normalize("NFC", text).strip()
    if (not text or len(text) > MAX_NAME
            or any(unicodedata.category(c).startswith("C") for c in text)):
        raise TemplateError("Liste adı geçersiz: boş olamaz, en çok 100 karakter olabilir.")
    return text


def _key(name: str) -> str:
    return turkish_upper(name)


def _variant(text: object) -> str:
    if not isinstance(text, str):
        raise TemplateError("Etiket metin olmalı.")
    text = unicodedata.normalize("NFC", text).strip()
    if not text or not compare_key(text, ()):
        raise TemplateError("Etiket boş olamaz.")
    if any(unicodedata.category(c).startswith("C") for c in text):
        raise TemplateError("Etiket denetim karakteri içeremez.")
    return text


def _dedupe(variants: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    result = []
    for text in variants:
        key = compare_key(text, ())
        if key not in seen:
            seen.add(key)
            result.append(text)
    return result


@dataclass
class LabelList:
    name: str
    kind: str = ""
    variants: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"name": self.name, "kind": self.kind, "variants": list(self.variants)}

    @classmethod
    def from_dict(cls, data: object) -> LabelList:
        if not isinstance(data, dict) or not isinstance(data.get("variants"), list):
            raise TemplateError("Etiket listesi dosyası bozuk: liste okunamadı.")
        kind = data.get("kind", "")
        if not isinstance(kind, str):
            raise TemplateError("Etiket listesi dosyası bozuk: tür metin olmalı.")
        return cls(_name(data.get("name")), unicodedata.normalize("NFC", kind).strip(),
                   _dedupe(_variant(v) for v in data["variants"]))


def merge_lists(existing: LabelList, incoming: LabelList) -> LabelList:
    """The union: existing variants first, then the incoming ones that are new."""
    return LabelList(existing.name, existing.kind,
                     _dedupe([*existing.variants, *incoming.variants]))


def same_variants(a: LabelList, b: LabelList) -> bool:
    return ({compare_key(v, ()) for v in a.variants}
            == {compare_key(v, ()) for v in b.variants})


class LabelLists(Mapping):
    """The shared lists as they were read once (by name, Turkish case ignored): what reading
    and revision checks use, so no file is opened per call. `problem` names a lists file that
    could not be read; the lists are then empty, as if there were none."""

    def __init__(self, items: Iterable[LabelList] = (), problem: str | None = None) -> None:
        self._items = {_key(item.name): item for item in items}
        self.problem = problem

    def __getitem__(self, name: str) -> LabelList:
        return self._items[_key(unicodedata.normalize("NFC", name or "").strip())]

    def __iter__(self) -> Iterator[str]:
        return (item.name for item in self._items.values())

    def __len__(self) -> int:
        return len(self._items)

    def get(self, name, default=None):
        try:
            return self[name]
        except KeyError:
            return default

    def all(self) -> list[LabelList]:
        return sorted(self._items.values(), key=lambda item: _key(item.name))


# path -> ((mtime_ns, size), lists): the file is parsed again only when it changed
_read_cache: dict[str, tuple[tuple[int, int], list[LabelList]]] = {}
_cache_lock = threading.Lock()


def _copies(lists: Iterable[LabelList]) -> list[LabelList]:
    return [LabelList(item.name, item.kind, list(item.variants)) for item in lists]


class LabelListStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    @property
    def path(self) -> Path:
        return self.root / LISTS_FILE

    def _load(self) -> list[LabelList]:
        """The lists in the file; parsed once per version of the file (its time and size)."""
        if not self.path.is_file():
            return []
        try:
            stat = os.stat(self.path)
        except OSError:
            return self._parse()  # names the file
        stamp, key = (stat.st_mtime_ns, stat.st_size), str(self.path)
        with _cache_lock:
            cached = _read_cache.get(key)
        if cached is not None and cached[0] == stamp:
            return _copies(cached[1])
        lists = self._parse()
        with _cache_lock:
            _read_cache[key] = (stamp, _copies(lists))
        return lists

    def snapshot(self) -> LabelLists:
        """The lists read once, for a template map. A file that cannot be read gives no lists
        and its problem (never an exception: reading goes on without shared lists)."""
        try:
            return LabelLists(self._load())
        except TemplateError as error:
            return LabelLists((), str(error))

    def _parse(self) -> list[LabelList]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8-sig"))
            if (not isinstance(data, dict) or data.get("format") != LISTS_FORMAT
                    or not isinstance(data.get("lists"), list)):
                raise TemplateError("bu bir etiket listesi dosyası değil")
            if (isinstance(data.get("version"), bool) or not isinstance(data.get("version"), int)
                    or data["version"] > LISTS_VERSION):
                raise TemplateError("sürümü desteklenmiyor")
            return [LabelList.from_dict(item) for item in data["lists"]]
        except (OSError, ValueError, OverflowError, RecursionError) as error:
            raise TemplateError(
                f"Etiket listeleri dosyası okunamadı: {self.path} ({error})") from error

    def _save(self, lists: list[LabelList]) -> None:
        from evrakci.pipeline.templates.store import _atomic  # store imports this module too

        data = {"format": LISTS_FORMAT, "version": LISTS_VERSION,
                "lists": [item.to_dict() for item in lists]}
        with _cache_lock:  # never trust a time stamp the write may leave unchanged
            _read_cache.pop(str(self.path), None)
        _atomic(self.path, json.dumps(data, ensure_ascii=False, indent=1).encode("utf-8"))

    def all(self) -> list[LabelList]:
        return sorted(self._load(), key=lambda item: _key(item.name))

    def get(self, name: str) -> LabelList | None:
        key = _key(unicodedata.normalize("NFC", name or "").strip())
        return next((item for item in self._load() if _key(item.name) == key), None)

    def _require(self, lists: list[LabelList], name: str) -> LabelList:
        key = _key(unicodedata.normalize("NFC", name or "").strip())
        for item in lists:
            if _key(item.name) == key:
                return item
        raise TemplateError(f"Ortak etiket listesi yok: {name}")

    def create(self, name: str, kind: str = "", variants: Iterable[str] = ()) -> LabelList:
        name = _name(name)
        lists = self._load()
        if any(_key(item.name) == _key(name) for item in lists):
            raise TemplateError(f"Bu adla bir ortak etiket listesi zaten var: {name}")
        created = LabelList(name, unicodedata.normalize("NFC", kind or "").strip(),
                            _dedupe(_variant(v) for v in variants))
        self._save([*lists, created])
        return created

    def put(self, item: LabelList) -> None:
        """Add or replace a whole list (used by import)."""
        lists = self._load()
        item = LabelList.from_dict(item.to_dict())
        key = _key(item.name)
        self._save([item if _key(x.name) == key else x for x in lists]
                   if any(_key(x.name) == key for x in lists) else [*lists, item])

    def add(self, name: str, variant: str) -> LabelList:
        """Add a variant; one the list already has (by comparison key) is not added twice."""
        lists = self._load()
        item = self._require(lists, name)
        item.variants = _dedupe([*item.variants, _variant(variant)])
        self._save(lists)
        return item

    def remove(self, name: str, variant: str) -> LabelList:
        lists = self._load()
        item = self._require(lists, name)
        key = compare_key(variant, ())
        kept = [v for v in item.variants if compare_key(v, ()) != key]
        if len(kept) == len(item.variants):
            raise TemplateError(f"Bu etiket listede yok: {variant}")
        item.variants = kept
        self._save(lists)
        return item

    def delete(self, name: str, templates: Iterable[Template] | object) -> None:
        """Refused while a template uses the list. `templates` is the templates (or a
        TemplateStore, whose templates are listed)."""
        lists = self._load()
        item = self._require(lists, name)
        used = used_by(item.name, templates)
        if used:
            raise TemplateError(f"Ortak liste şu şablonlarda kullanılıyor: {', '.join(used)}.")
        self._save([x for x in lists if x is not item])


def used_by(name: str, templates: Iterable[Template] | object) -> list[str]:
    """Names of the templates whose label sections use the shared list `name`."""
    if hasattr(templates, "list"):
        templates = templates.list()
    key = _key(name)
    return sorted(
        t.name for t in templates  # type: ignore[union-attr]
        if any(s.anchor is not None and s.anchor.shared is not None
               and _key(s.anchor.shared) == key
               for v in t.variables for s in v.sections))


class TemplateMap(dict):
    """Loaded templates by id, carrying the shared label lists they were loaded with, so
    every place that compares revisions (export checks, reading, plans) resolves them the
    same way without a new parameter. Give it `LabelListStore.snapshot()`: the file is read
    once, when the map is built, never per revision."""

    def __init__(self, items=(), lists=None):
        super().__init__(items)
        self.lists = lists

    def copy(self):
        return TemplateMap(self, self.lists)

    __copy__ = copy

    def with_(self, changes: Mapping) -> TemplateMap:
        """A copy with `changes` (id -> template) put in; the lists are kept."""
        return TemplateMap({**self, **changes}, self.lists)


def with_templates(templates, changes: Mapping):
    """`templates` with `changes` put in, keeping the label lists a TemplateMap carries.
    Use this, never `{**templates, ...}`, wherever a map is rebuilt for revision checks."""
    if isinstance(templates, TemplateMap):
        return templates.with_(changes)
    return {**templates, **changes}


def lists_of(templates) -> LabelListStore | None:
    """The shared label lists a template mapping carries (None for a plain dict)."""
    return getattr(templates, "lists", None)


def resolved_labels(anchor: Anchor, lists: LabelListStore | Mapping[str, LabelList]) -> list[str]:
    """The anchor's own labels, then the shared list's variants, duplicates (by comparison
    key) dropped, in that order."""
    shared: list[str] = []
    if anchor.shared is not None:
        item = lists.get(anchor.shared)
        if item is None:  # a lists file that could not be read is named, not hidden
            raise TemplateError(getattr(lists, "problem", None)
                                or f"Ortak etiket listesi yok: {anchor.shared}")
        shared = item.variants
    return _dedupe([*anchor.labels, *shared])
