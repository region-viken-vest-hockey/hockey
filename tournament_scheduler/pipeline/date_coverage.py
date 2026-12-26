"""Coverage record for scrapers that can name every calendar day they were shown.

A source proves the absence of a booking only when each requested day was actually
delivered: a week the page displayed, or a date range the API answered. Anything
else stays ``partial``, and the reasons travel with the events.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from datetime import date, datetime, timedelta
from typing import Any

from .source_integrity import INTEGRITY_COMPLETE, INTEGRITY_PARTIAL


def iter_days(start: date, end: date) -> Iterator[date]:
    current = start
    while current <= end:
        yield current
        current += timedelta(days=1)


def missing_date_ranges(inspected: set[date], start: date, end: date) -> list[tuple[date, date]]:
    """Return the contiguous ``[start, end]`` date ranges in *start*..*end* not inspected."""

    missing: list[tuple[date, date]] = []
    for day in iter_days(start, end):
        if day in inspected:
            continue
        if missing and missing[-1][1] == day - timedelta(days=1):
            missing[-1] = (missing[-1][0], day)
        else:
            missing.append((day, day))
    return missing


def summarize_ranges(ranges: list[tuple[date, date]], limit: int = 5) -> str:
    shown = ", ".join(
        start.isoformat() if start == end else f"{start.isoformat()}..{end.isoformat()}"
        for start, end in ranges[:limit]
    )
    return shown if len(ranges) <= limit else f"{shown} (+{len(ranges) - limit} flere)"


def delivered_days_coverage(
    source_label: str,
    delivered: Iterable[date],
    start_date: datetime,
    end_date: datetime,
    exceptions: Iterable[str],
) -> dict[str, Any]:
    """Build the record: complete only when every requested day was delivered without exceptions."""

    start, end = start_date.date(), end_date.date()
    problems = list(exceptions)
    missing = missing_date_ranges(set(delivered), start, end)
    if missing:
        problems.append(f"{source_label}-dekningen manglet datoer: {summarize_ranges(missing)}.")
    complete = not problems
    return {
        "requested_start": start.isoformat(),
        "requested_end": end.isoformat(),
        "observed_start": start.isoformat() if complete else None,
        "observed_end": end.isoformat() if complete else None,
        "status": INTEGRITY_COMPLETE if complete else INTEGRITY_PARTIAL,
        "navigation_complete": complete,
        "exceptions": problems,
    }


__all__ = ["delivered_days_coverage", "iter_days", "missing_date_ranges", "summarize_ranges"]
