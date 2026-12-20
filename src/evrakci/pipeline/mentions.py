"""Firm names found anywhere in a page's text.

Most pages of a firm's file name the firm somewhere, but only a few of them beside a label the
template knows. Once a name was read for certain on one page, it is looked for in the text of
every other page that was read, in full or shortened the way letters do it: its first words and
the legal form ("ALFA ÖRNEK LTD.ŞTİ." for "ALFA ÖRNEK GIDA LİMİTED ŞİRKETİ"). A name found this
way only ties its page to that firm (`firms.link_firms`); it is never a value, never makes a
firm and is not shown to staff.

Pure text work: nothing is read here.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from evrakci.pipeline.templates.keys import bounded_distance, compare_key
from evrakci.pipeline.templates.locate import Line
from evrakci.pipeline.templates.values import SectionReading, VariableValue

__all__ = ["MENTIONS", "find_names", "mention_value", "mentioned_names", "page_text_key"]

# Where a page keeps the names found in its text, beside its variables' values. Variable keys
# never hold a space, so no variable can have this key.
MENTIONS = "gecen unvanlar"

MIN_NAME = 20  # letters and digits: a shorter name could be part of any text
HEAD = 10  # these first ones must be exact: the start is what tells two firms apart
OFF_SHARE = 0.15  # of the name's length: how far the whole name may be off
SHORT_WORDS = 2  # a shortened name keeps at least this many of the first words
LEGAL_FORMS = (("LİMİTED", "LTD"), ("ANONİM", "AŞ"))  # in full, shortened


def page_text_key(lines: Sequence[Line], equivalents: Sequence[tuple[str, str]]) -> str:
    """The page's text in reading order as one comparison key (a name may run over two lines)."""
    return compare_key(" ".join(w.text for line in lines for w in line.words), equivalents)


def _starts_with(text: str, name: str, limit: int) -> bool:
    """`text` starts with `name`, at most `limit` edits off."""
    previous = list(range(len(text) + 1))
    for i, a in enumerate(name, 1):
        current = [i]
        for j, b in enumerate(text, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (a != b)))
        if min(current) > limit:
            return False
        previous = current
    return min(previous) <= limit


def _names(text: str, name: str) -> bool:
    limit = int(OFF_SHARE * len(name))
    at = text.find(name[:HEAD])
    while at >= 0:
        if _starts_with(text[at:at + len(name) + limit], name, limit):
            return True
        at = text.find(name[:HEAD], at + 1)
    return False


def _short_forms(key: str, name: str) -> tuple[str, ...]:
    """The keys a letter may shorten the name to: its first words, then its legal form."""
    ends: list[str] = []
    for spellings in LEGAL_FORMS:
        if any(form in key[HEAD:] for form in spellings):
            ends.extend(spellings)
    words = name.split()
    shorts: list[str] = []
    for count in range(SHORT_WORDS, len(words)):
        start = compare_key(" ".join(words[:count]), ())
        if len(start) >= HEAD and key.startswith(start):
            shorts.extend(start + end for end in ends)
    return tuple(shorts)


def _one_name(keys: Sequence[str]) -> bool:
    """The keys are one name, read a little differently."""
    limit = int(OFF_SHARE * len(keys[0]))
    return all(bounded_distance(keys[0], key, limit) <= limit for key in keys[1:])


def find_names(texts: Mapping[str, str], known: Mapping[str, str]) -> dict[str, tuple[str, ...]]:
    """Page id -> the known names (as written) in its text. `texts` are page text keys, `known`
    maps a name's comparison key to its text."""
    names = [(key, name, _short_forms(key, name)) for key, name in known.items()
             if len(key) >= MIN_NAME]
    found: dict[str, tuple[str, ...]] = {}
    for pid, text in texts.items():
        here = [name for key, name, _ in names if _names(text, key)]
        if not here:
            # a short form that fits two different names says nothing
            short = [(key, name) for key, name, forms in names if any(f in text for f in forms)]
            if short and _one_name([key for key, _ in short]):
                here = [name for _, name in short]
        if here:
            found[pid] = tuple(here)
    return found


def mention_value(names: Sequence[str]) -> VariableValue:
    return VariableValue("", 0.0, None, True, "",
                         tuple(SectionReading(-1, name, 0.0) for name in names))


def mentioned_names(values: Mapping[str, VariableValue]) -> tuple[str, ...]:
    value = values.get(MENTIONS)
    return tuple(r.text for r in value.readings) if value is not None else ()
