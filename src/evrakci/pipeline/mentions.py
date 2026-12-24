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

import re
from collections.abc import Mapping, Sequence

from evrakci.pipeline.templates.keys import bounded_distance, compare_key, start_distance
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


_FORM_WORDS = ("ŞİRKETİ", "ŞİRKET", "ŞTİ")  # a firm name ends at its legal form
_FORM_STARTS = ("LİMİTED", "LTD", "ANONİM", "KOLLEKTİF", "KOMANDİT")  # which starts with these
_BRANCH = "ŞUBESİ"
_SHORT_AS = re.compile(r"A\.?Ş\.?,?")  # "A.Ş.": the whole legal form in one word
BRANCH_WORDS = 3  # the place of a branch: at most this many words between the form and ŞUBESİ


def _word_is(word: str, wanted: str) -> bool:
    key = compare_key(word, ())
    return key == wanted or (len(wanted) >= 6 and bounded_distance(key, wanted, 1) <= 1)


def _form_at(words: Sequence[re.Match]) -> int | None:
    """The index of the word that ends a firm name's legal form, if any."""
    return next((i for i, word in enumerate(words)
                 if any(_word_is(word.group(), form) for form in _FORM_WORDS)
                 or _SHORT_AS.fullmatch(word.group())), None)


def has_legal_form(text: str) -> bool:
    return _form_at(list(re.finditer(r"\S+", text))) is not None


def name_end(text: str) -> str:
    """A firm name as read, cut where it ends: after its legal form ("LİMİTED ŞİRKETİ",
    "LTD. ŞTİ.", "A.Ş.") and a branch that follows it ("ÖRNEKKÖY ŞUBESİ"). What a label's
    line holds after that is the next field (an address). A name with no legal form is kept."""
    words = list(re.finditer(r"\S+", text))
    at = _form_at(words)
    if at is None:
        return text
    last = next((word for word in words[at + 1:at + 2 + BRANCH_WORDS]
                 if _word_is(word.group(), _BRANCH)), words[at])
    return text[:last.end()].rstrip(" ,;:")


def name_base(text: str) -> str:
    """A firm name without its legal form and what follows it (a branch): "ALFA ÖRNEK GIDA"
    for "ALFA ÖRNEK GIDA LİMİTED ŞİRKETİ ÖRNEKKÖY ŞUBESİ". A name with no legal form, or
    nothing before it, is kept."""
    words = list(re.finditer(r"\S+", text))
    at = _form_at(words)
    if at is None:
        return text
    if not _SHORT_AS.fullmatch(words[at].group()):
        while at > 0 and any(_word_is(words[at - 1].group(), start) for start in _FORM_STARTS):
            at -= 1
    base = text[:words[at].start()].rstrip(" ,;:-|")
    return base or text


def page_text_key(lines: Sequence[Line], equivalents: Sequence[tuple[str, str]]) -> str:
    """The page's text in reading order as one comparison key (a name may run over two lines)."""
    return compare_key(" ".join(w.text for line in lines for w in line.words), equivalents)


def _names(text: str, name: str) -> bool:
    limit = int(OFF_SHARE * len(name))
    at = text.find(name[:HEAD])
    while at >= 0:
        if start_distance(text[at:at + len(name) + limit], name) <= limit:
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
    by_start: dict[str, list[int]] = {}
    for number, (key, _, _) in enumerate(names):
        by_start.setdefault(key[:HEAD], []).append(number)
    for pid, text in texts.items():
        # every way a name is found begins with its first letters: most pages hold few of them
        begun = by_start.keys() & {text[i:i + HEAD] for i in range(len(text) - HEAD + 1)}
        if not begun:
            continue
        possible = [names[number] for number in sorted(
            number for start in begun for number in by_start[start])]
        here = [name for key, name, _ in possible if _names(text, key)]
        if not here:
            # a short form that fits two different names says nothing
            short = [(key, name) for key, name, forms in possible
                     if any(f in text for f in forms)]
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
