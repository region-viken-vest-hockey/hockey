"""Coverage proof records for the Outlook/ForumBooking/Sportello scraper."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from .source_integrity import INTEGRITY_COMPLETE, INTEGRITY_PARTIAL


def _missing_date_ranges(
    inspected: set[date],
    start: date,
    end: date,
) -> list[tuple[date, date]]:
    missing: list[tuple[date, date]] = []
    run_start: date | None = None
    current = start
    while current <= end:
        if current not in inspected:
            if run_start is None:
                run_start = current
        elif run_start is not None:
            missing.append((run_start, current - timedelta(days=1)))
            run_start = None
        current += timedelta(days=1)
    if run_start is not None:
        missing.append((run_start, end))
    return missing


def _outlook_coverage_record(
    inspected_dates: list[date],
    start_date: datetime,
    end_date: datetime,
    exceptions: list[str],
    verified_months: list[date] | None = None,
    completeness_proven: bool = False,
) -> dict[str, Any]:
    """Build the Outlook coverage record.

    ``verified_months`` are months whose view was navigated to, confirmed by the
    calendar's own displayed-month control and observed to be fully loaded. When
    every requested day falls in a verified month the record is complete with
    ``navigation_complete=True`` *only when* ``completeness_proven`` is set by a
    source-specific independent signal (e.g. a finished data response); stable
    HTML and one parsed event cannot prove a month fully loaded. Any gap, navigation error or unverifiable load
    stays partial. Without verified months (date-parameter pages, which expose no
    independent load proof) coverage is never claimed.
    """
    requested_start = start_date.date()
    requested_end = end_date.date()
    inspected = sorted(set(inspected_dates))
    event_observed_start = min(inspected).isoformat() if inspected else None
    event_observed_end = max(inspected).isoformat() if inspected else None
    base: dict[str, Any] = {
        "requested_start": requested_start.isoformat(),
        "requested_end": requested_end.isoformat(),
        "observed_start": None,
        "observed_end": None,
        "event_observed_start": event_observed_start,
        "event_observed_end": event_observed_end,
        "event_observed_day_count": len(inspected),
        "requested_day_count": (requested_end - requested_start).days + 1,
    }
    if exceptions:
        return {
            **base,
            "status": INTEGRITY_PARTIAL,
            "navigation_complete": False,
            "exceptions": list(exceptions),
        }
    # A stable view is not by itself proof that data loaded: a period that
    # yielded no events at all may be a failed/empty data fetch, so stay partial.
    if verified_months and inspected:
        verified = set(verified_months)
        covered: set[date] = set()
        current = requested_start
        while current <= requested_end:
            if current.replace(day=1) in verified:
                covered.add(current)
            current += timedelta(days=1)
        missing = _missing_date_ranges(covered, requested_start, requested_end)
        if missing:
            summary = ", ".join(
                s.isoformat() if s == e else f"{s.isoformat()}..{e.isoformat()}"
                for s, e in missing[:5]
            )
            return {
                **base,
                "status": INTEGRITY_PARTIAL,
                "navigation_complete": False,
                "exceptions": [
                    f"Outlook-kalenderen hadde ikke verifisert innlastede måneder for: {summary}; kalenderdekningen er ikke bekreftet."
                ],
            }
        if not completeness_proven:
            return {
                **base,
                "status": INTEGRITY_PARTIAL,
                "navigation_complete": False,
                "exceptions": [
                    "Outlook-månedene er navigert og stabile, men kilden har ingen uavhengig bekreftelse "
                    "på at hele månedens hendelsesdata er lastet; dekningen er ikke bevist."
                ],
            }
        return {
            **base,
            "observed_start": requested_start.isoformat(),
            "observed_end": requested_end.isoformat(),
            "status": INTEGRITY_COMPLETE,
            "navigation_complete": True,
            "exceptions": [],
        }
    if not inspected:
        return {
            **base,
            "status": INTEGRITY_PARTIAL,
            "navigation_complete": False,
            "exceptions": ["Outlook-kalenderen viste ingen datoer som kunne bekrefte dekning."],
        }
    missing = _missing_date_ranges(set(inspected), requested_start, requested_end)
    if missing:
        summary = ", ".join(
            start.isoformat() if start == end else f"{start.isoformat()}..{end.isoformat()}"
            for start, end in missing[:5]
        )
        more = "" if len(missing) <= 5 else f" (+{len(missing) - 5} flere)"
        missing_days = sum((end - start).days + 1 for start, end in missing)
        return {
            **base,
            "status": INTEGRITY_PARTIAL,
            "navigation_complete": False,
            "exceptions": [
                f"Outlook event-data hadde ingen hentede hendelser for {missing_days} dato(er): {summary}{more}; kalenderdekningen er ikke uavhengig bekreftet."
            ],
        }
    return {
        **base,
        "status": INTEGRITY_PARTIAL,
        "navigation_complete": False,
        "exceptions": [
            "Outlook browser-skrapingen har ikke uavhengig bevis for at event-data var ferdig lastet for hele perioden."
        ],
    }
