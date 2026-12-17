"""Fixing read values: staff corrections always win over later readings."""

from __future__ import annotations

import unicodedata
from dataclasses import replace

from evrakci.pipeline.cuts import Document, current_read_error, current_values, record_values
from evrakci.pipeline.job import Job
from evrakci.pipeline.templates.model import Template, template_revision
from evrakci.pipeline.templates.values import VariableValue


def _values(job: Job, document: Document) -> dict[str, VariableValue]:
    values = current_values(job, document)
    if values is None:
        raise KeyError("değerler okunmadı")
    return values


def _clean(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).split())


REQUIRED_EMPTY = "Zorunlu değer boş bırakılamaz; Kontrol'e alındı."


def set_value(job: Job, document: Document, key: str, text: str, required: bool = False) -> bool:
    """The user's own value: confident, no longer flagged, kept on re-reading.

    A required variable with an empty text is not stored as reviewed: it waits for a check
    again, with what was read as the suggestion (the state `revert_value` makes), and the
    result is False. Anything else returns True.

    The key may be new: a variable added to the template after the document was read.
    What was read stays in `readings`, so the correction can be undone.
    """
    values = _values(job, document)
    old = values.get(key)
    readings = old.readings if old is not None else ()
    suggestion = (old.suggestion or (old.value if not old.edited else "")) if old else ""
    cleaned = _clean(text)
    if required and not cleaned:
        values[key] = VariableValue("", 0.0, None, True, suggestion, readings, False)
        return False
    values[key] = VariableValue(cleaned, 1.0, None, False, suggestion, readings, True)
    return True


def accept_suggestion(job: Job, document: Document, key: str) -> None:
    values = _values(job, document)
    if key not in values:
        raise KeyError(key)
    value = values[key]
    if not value.flagged or not value.suggestion:
        raise ValueError("öneri yok")
    values[key] = replace(value, value=_clean(value.suggestion), confidence=1.0, flagged=False,
                          edited=True)


def can_revert(value: VariableValue) -> bool:
    """True when the value was corrected or confirmed and the machine had read something
    (a reading or a suggestion) to go back to."""
    return value.edited and bool(value.readings or value.suggestion)


def revert_value(job: Job, document: Document, key: str) -> None:
    """Undo the user's correction: the value waits for a check again, with what was read as
    its suggestion, and the next reading may replace it."""
    values = _values(job, document)
    if key not in values:
        raise KeyError(key)
    value = values[key]
    values[key] = VariableValue("", 0.0, None, True, value.suggestion, value.readings, False)


def store_reading(
    job: Job,
    document: Document,
    template_id: str,
    values: dict[str, VariableValue],
    revision: str = "",
) -> None:
    """Store freshly read values; the user's own corrections always win over a new reading."""
    values = dict(values)
    previous = current_values(job, document) or {}
    for key, old in previous.items():
        if old.edited and key in values:
            values[key] = old
    record_values(job, document, template_id, values, revision)


def needs_reading(job: Job, document: Document, template: Template, lists=None) -> bool:
    """True when the document has no values for this template as it is now.

    That is: never read, read from other pages or another template, read with an older
    version of the template (boxes, pages or threshold changed), a variable was added, or
    the last attempt failed.
    """
    values = current_values(job, document)
    if values is None or current_read_error(job, document) is not None:
        return True
    if any(v.key not in values for v in template.variables):
        return True
    source = job.value_sources.get(document.page_ids[0])
    return (bool(source and source.revision)
            and source.revision != template_revision(template, lists))
