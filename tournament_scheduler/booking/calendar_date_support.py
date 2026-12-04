"""Whether stored calendar evidence can support a free-ice claim for one date.

Composes the existing booking-assessment owners (source trust/integrity/coverage
projection and date-coverage support); it adds no coverage rule of its own.
States stay distinct: ``missing`` (no evidence recorded for the host),
``untrusted`` (evidence exists but may not support any claim), ``not_covered``
(trusted, but the observed window or integrity does not prove this date) and
``covered``. An empty but covered calendar is genuinely free, so the owner's
``no_other_events_in_source`` reason (an identity-loss concern) is not a gap.
"""

from __future__ import annotations

from typing import Any, Mapping

from tournament_scheduler.booking.source_coverage import source_supports_date_coverage
from tournament_scheduler.booking.assessment_sources import assessment_sources
from tournament_scheduler.booking.calendar_evidence import iter_events

COVERED, UNTRUSTED, MISSING, NOT_COVERED = "covered", "untrusted", "missing", "not_covered"


def host_calendar_source(problem: Mapping[str, Any], host: str) -> dict[str, Any]:
    sources, _, _ = assessment_sources(
        problem=problem, tournaments=[{"host_club": host}], events=list(iter_events(problem))
    )
    return sources[host]


def date_support(source: Mapping[str, Any], day_iso: str) -> dict[str, Any]:
    if source["status"] == "missing":
        return {"state": MISSING, "reasons": ["calendar_evidence_missing"]}
    if source["source_trust"] != "trusted":
        return {"state": UNTRUSTED, "reasons": [f"source_{source['source_trust']}", f"status_{source['status']}"]}
    covered, reasons = source_supports_date_coverage(
        tournament={"date": day_iso}, source=source, date_window_days=0
    )
    return {"state": COVERED if covered else NOT_COVERED, "reasons": reasons}
