"""Value shapes: short masks the user types to say what a variable's value looks like.

`#` is one digit, `@` one letter (Turkish letters included), `+` after either means one or
more of it, anything else stands for itself. The masks live in the user's template; nothing
here knows any field.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from evrakci.pipeline.templates.model import TemplateError

__all__ = ["compile_shape", "matches", "shape_suggestion"]

_DIGIT = "[0-9]"
_LETTER = r"[^\W\d_]"

# OCR confusions: what a letter is often misread as a digit, and the way back.
_TO_DIGIT = {"O": "0", "o": "0", "I": "1", "l": "1", "S": "5", "s": "5",
             "B": "8", "Z": "2", "z": "2"}
_TO_LETTER = {"0": ("O", "o"), "1": ("I", "l"), "5": ("S", "s"), "8": ("B", "b"),
              "2": ("Z", "z")}


def compile_shape(mask: str) -> re.Pattern:
    if not isinstance(mask, str) or not mask.strip():
        raise TemplateError("Biçim boş olamaz.")
    mask = mask.strip()
    parts: list[str] = []
    previous_class = False
    for char in mask:
        if char == "+":
            if not previous_class:
                raise TemplateError(
                    f"Biçimde + yalnızca # veya @ işaretinden sonra olabilir: {mask}")
            parts[-1] += "+"
            previous_class = False
            continue
        previous_class = char in "#@"
        parts.append(_DIGIT if char == "#" else _LETTER if char == "@" else re.escape(char))
    return re.compile("".join(parts), re.IGNORECASE)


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
