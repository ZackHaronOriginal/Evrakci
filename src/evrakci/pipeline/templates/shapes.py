"""Value shapes: short masks the user types to say what a variable's value looks like.

`#` is one digit, `@` one letter (Turkish letters included), `*` any one character. After
any of them, `+` means one or more of it and `{n}`, `{n-m}` or `{n-}` exactly n, n to m, or
n or more of it. Anything else stands for itself. The masks live in the user's template;
nothing here knows any field.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import replace

from evrakci.pipeline.templates.model import Template, TemplateError, Variable
from evrakci.pipeline.templates.values import SectionReading, VariableValue, strip_suffix

__all__ = ["DATE", "NUMBER", "SHAPE_PROBLEM", "TEXT", "build_shape", "compile_shape",
           "judge_value", "judged", "matches", "shape_problem", "shape_suggestion"]

SHAPE_PROBLEM = "Biçime uymuyor"  # a reading's problem when it fits none of the shapes

_DIGIT = "[0-9]"
_LETTER = r"[^\W\d_]"

# OCR confusions: what a letter is often misread as a digit, and the way back.
_TO_DIGIT = {"O": "0", "o": "0", "I": "1", "l": "1", "S": "5", "s": "5",
             "B": "8", "Z": "2", "z": "2"}
_TO_LETTER = {"0": ("O", "o"), "1": ("I", "l"), "5": ("S", "s"), "8": ("B", "b"),
              "2": ("Z", "z")}


_CLASSES = {"#": _DIGIT, "@": _LETTER, "*": "."}
_RANGE = re.compile(r"\{(\d{1,3})(?:(-)(\d{0,3}))?\}")  # counts up to 999
# More than one open-ended "any character" part makes matching backtrack without end.
_OPEN_ANY = re.compile(r"\.(\+|\{\d+,\})")


def compile_shape(mask: str) -> re.Pattern:
    if not isinstance(mask, str) or not mask.strip():
        raise TemplateError("Biçim boş olamaz.")
    mask = mask.strip()
    parts: list[str] = []
    previous_class = False
    i = 0
    while i < len(mask):
        char = mask[i]
        if char in "+{":
            if not previous_class:
                raise TemplateError(
                    f"Biçimde {char} yalnızca #, @ veya * işaretinden sonra olabilir: {mask}")
            if char == "+":
                parts[-1] += "+"
                i += 1
            else:
                found = _RANGE.match(mask, i)
                least = int(found.group(1)) if found else 0
                most = (found.group(3) or "") if found else ""
                if not found or least < 1 or (most and int(most) < least):
                    raise TemplateError(f"Biçimde sayı aralığı yanlış yazılmış: {mask}")
                parts[-1] += (f"{{{least},{most}}}" if found.group(2)
                              else f"{{{least}}}")
                i = found.end()
            previous_class = False
            continue
        previous_class = char in _CLASSES
        parts.append(_CLASSES.get(char, re.escape(char)))
        i += 1
    pattern = "".join(parts)
    if len(_OPEN_ANY.findall(pattern)) > 1:
        raise TemplateError(f"Biçimde sınırsız * yalnızca bir kez olabilir: {mask}")
    try:
        return re.compile(pattern, re.IGNORECASE)
    except (re.error, OverflowError) as error:
        raise TemplateError(f"Biçim anlaşılamadı: {mask}") from error


NUMBER, TEXT, DATE = "sayi", "metin", "tarih"  # the kinds `build_shape` makes a mask for


def build_shape(kind: str, least: int | None = None, most: int | None = None) -> str:
    """The mask of a whole number or a text of `least` to `most` digits or characters (None:
    no limit), or of a date (gg.aa.yyyy)."""
    if kind == DATE:
        return "##.##.####"
    sign = "#" if kind == NUMBER else "*"
    if least is None and most is None:
        return sign + "+"
    low = least or 1
    if most is None:
        return f"{sign}{{{low}-}}"
    return f"{sign}{{{low}}}" if low == most else f"{sign}{{{low}-{most}}}"


def _compiled(shapes: Sequence[str]) -> list[re.Pattern]:
    return [compile_shape(mask) for mask in shapes]


def matches(value: str, shapes: Sequence[str]) -> bool:
    """True when there are no shapes, or when any one shape matches all of the value."""
    if not shapes:
        return True
    text = value.strip()
    return any(pattern.fullmatch(text) for pattern in _compiled(shapes))


def _letter_for(digit: str, text: str, i: int) -> str:
    upper, lower = _TO_LETTER[digit]
    near = [c for c in (text[i - 1] if i else "", text[i + 1] if i + 1 < len(text) else "")
            if c.isalpha()]
    return lower if any(c.islower() for c in near) else upper


def shape_suggestion(value: str, shapes: Sequence[str]) -> str | None:
    """The value with exactly one commonly confused character fixed so that it matches a
    shape; None when it already matches, or when no fix or more than one fix works."""
    if not shapes:
        return None
    text = value.strip()
    patterns = _compiled(shapes)
    if any(p.fullmatch(text) for p in patterns):
        return None
    fixes: set[str] = set()
    for i, char in enumerate(text):
        options = {_TO_DIGIT[char]} if char in _TO_DIGIT else set()
        if char in _TO_LETTER:
            options.add(_letter_for(char, text, i))
        for option in options:
            fixed = text[:i] + option + text[i + 1:]
            if any(p.fullmatch(fixed) for p in patterns):
                fixes.add(fixed)
    return next(iter(fixes)) if len(fixes) == 1 else None


def shape_problem(shapes: Sequence[str]) -> str:
    """"Biçime uymuyor: ###, ####": the problem of a reading that fits none of `shapes`."""
    return f"{SHAPE_PROBLEM}: " + ", ".join(shapes)


def _misfit(reading: SectionReading) -> bool:
    return (reading.problem or "").startswith(SHAPE_PROBLEM)


def judge_value(template: Template, variable: Variable, value: VariableValue,
                flag_misfits: bool = True) -> VariableValue:
    """A stored value judged again by the variable's shapes as they are now (spec 2026-12-17
    section 5.2): shapes are not part of `template_revision`, so adding or removing one never
    forces a re-read, and the flag is recomputed on the stored readings instead.

    - A value is judged the way `read_document` chose it: a reading that failed only its shape
      and fits now wins (the first one, in stored order, still above the threshold), so a
      value flagged for its shape is confident again once its reading fits.
    - Otherwise a confident value that fits no shape now is flagged ("Biçime uymuyor: ...");
      it is never changed silently: what was read becomes the suggestion (or its fix).

    Judging twice gives the same as judging once. A value staff typed or accepted (`edited`)
    is theirs and is left as it is. The vote, which weighs misfits itself, passes
    `flag_misfits=False`: a confident value that fails is then left for the vote to judge."""
    if value.edited:
        return value
    shapes = variable.shapes

    def clean(text: str) -> str:
        return strip_suffix(text, template.strip_suffixes) if variable.strip_suffixes else text

    def trusted() -> VariableValue | None:
        for i, reading in enumerate(value.readings):
            if (_misfit(reading) and reading.text
                    and reading.confidence >= template.min_confidence
                    and matches(clean(reading.text), shapes)):
                readings = list(value.readings)
                readings[i] = replace(reading, problem=None)
                section = reading.section if reading.section >= 0 else None
                return VariableValue(clean(reading.text), reading.confidence, section, False,
                                     "", tuple(readings))
        return None

    def renamed(readings) -> tuple[SectionReading, ...]:
        """The misfit problems naming the shapes as they are now."""
        return tuple(replace(r, problem=shape_problem(shapes)) if _misfit(r) else r
                     for r in readings)

    if value.flagged:
        found = trusted()
        if found is not None:
            return found
        if shapes and any(_misfit(r) and r.problem != shape_problem(shapes)
                          for r in value.readings):  # the shapes changed: name the new ones
            return replace(value, readings=renamed(value.readings))
        return value
    if not flag_misfits or not value.value or matches(value.value, shapes):
        return value
    found = trusted()  # an earlier reading failed only its old shape and fits now
    if found is not None:
        return found
    readings = list(value.readings)
    chosen = next((i for i, r in enumerate(readings)
                   if r.text and (r.section == value.section or value.section is None)
                   and value.value in (r.text, clean(r.text))), None)
    if chosen is None:
        section = -1 if value.section is None else value.section
        readings.append(SectionReading(section, value.value, value.confidence,
                                       shape_problem(shapes)))
    else:
        readings[chosen] = replace(readings[chosen], problem=shape_problem(shapes))
    suggestion = shape_suggestion(value.value, shapes) or value.value
    return VariableValue("", 0.0, None, True, suggestion, renamed(readings))


def judged(template: Template | None,
           values: Mapping[str, VariableValue] | None) -> dict[str, VariableValue] | None:
    """`values` (by variable key) with each value judged by the template's shapes as they are
    now (see `judge_value`); a new dict, the stored one is left as it is."""
    if values is None or template is None:
        return None if values is None else dict(values)
    variables = {v.key: v for v in template.variables}
    return {key: judge_value(template, variables[key], value) if key in variables else value
            for key, value in values.items()}
