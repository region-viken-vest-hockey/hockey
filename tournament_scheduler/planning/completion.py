"""Canonical notion of a *completed* tournament date.

A tournament (or an unplaced obligation for a tournament date) is completed when
its date is strictly before the report's reference day. The reference day comes
from the canonical export as-of timestamp, never from the wall clock, so output
is deterministic for a given as-of date.

Completed tournaments stay facts for verification, participation/fairness,
hosting-balance and history. Only action-oriented projections (manual follow-up,
actionable readiness reasons) call this module to separate "still actionable"
from "completed, no action".
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Iterable, Mapping


def reference_day(as_of: str | date | datetime | None) -> date | None:
    """Return the calendar day of an as-of value, or ``None`` when unusable."""
    if as_of is None or as_of == "":
        return None
    if isinstance(as_of, datetime):
        return as_of.date()
    if isinstance(as_of, date):
        return as_of
    try:
        return datetime.fromisoformat(str(as_of).strip()).date()
    except ValueError:
        return None


def is_completed(entry_date: Any, as_of: str | date | datetime | None) -> bool:
    """True when ``entry_date`` is a valid date strictly before the as-of day.

    Undated entries (obligations with no date) and unparseable values are never
    completed: absence of a date is not evidence that the work is done.
    """
    ref = reference_day(as_of)
    if ref is None or not entry_date:
        return False
    try:
        return datetime.fromisoformat(str(entry_date).strip()).date() < ref
    except ValueError:
        return False


def split_completed(
    entries: Iterable[Mapping[str, Any]], as_of: str | date | datetime | None, *, date_key: str = "date"
) -> tuple[list[Any], list[Any]]:
    """Split ``entries`` into ``(actionable, completed)`` preserving order."""
    actionable: list[Any] = []
    completed: list[Any] = []
    for entry in entries:
        value = entry.get(date_key) if isinstance(entry, Mapping) else None
        (completed if is_completed(value, as_of) else actionable).append(entry)
    return actionable, completed
