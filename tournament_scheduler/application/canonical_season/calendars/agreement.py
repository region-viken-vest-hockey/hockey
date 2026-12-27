"""Read-only check that the season and the club calendars agree, in both directions."""

from __future__ import annotations

import os
from datetime import date
from typing import Any, Collection, Mapping

from tournament_scheduler.booking.booking_vocabulary import OPERATIONAL_BOOKED
from tournament_scheduler.booking.calendar_agreement import (
    STATUS_AGREES,
    STATUS_MISMATCH,
    STATUS_NOT_PROVEN,
    calendar_agreement,
)
from tournament_scheduler.booking.interval_facts import tournament_occupancy_interval_facts
from tournament_scheduler.publication.baseline import (
    active_baseline,
    baseline_projection,
    effective_projection_from_canonical_schedule,
)
from tournament_scheduler.publication.projection_guard import diff_tournament_projection

from ..cancellation import cancelled_for_good
from ..shared import _resolve_plan_problem
from .completeness import calendar_completeness_audit

CALENDAR_AGREEMENT_SCHEMA_VERSION = 1
_EXIT_CODES = {STATUS_AGREES: 0, STATUS_MISMATCH: 1, STATUS_NOT_PROVEN: 2}


def season_calendar_agreement(
    service: Any,
    *,
    season: str,
    as_of: date | None = None,
    refresh: bool = False,
    accepted: Collection[str] = (),
    input_path: str | os.PathLike[str] = "input.xlsx",
) -> dict[str, Any]:
    """Compare the current season, the last published one and the club calendars.

    ``accepted`` names mismatches, by the ``id`` in the report, that a person decided to
    publish anyway. They stay in the report under ``accepted_mismatches``.
    """

    reference_day = as_of or date.today()
    audit = calendar_completeness_audit(
        service, season=season, as_of=reference_day, refresh=refresh, input_path=input_path
    )
    snapshot = service.load(season)
    baseline = active_baseline(snapshot.decisions)
    published = baseline_projection(baseline) if baseline else None
    booking = {
        str(row.get("tournament_id") or ""): row
        for row in service.booking_status_report(season=season).get("tournaments") or []
    }
    plan = snapshot.schedule.get("plan") or {}
    tournaments = plan.get("tournaments") or []
    problem = _resolve_plan_problem(snapshot.schedule, None, snapshot.decisions)
    report = calendar_agreement(
        events=audit["events"],
        sources=audit["sources"],
        tournaments=tournaments,
        planned_ends={
            str(row.get("id") or ""): tournament_occupancy_interval_facts(row, problem)["end_time"] for row in tournaments
        },
        booked_ids={key for key, row in booking.items() if row.get("operational_state") == OPERATIONAL_BOOKED},
        published=published,
        cancelled_for_good=cancelled_for_good(plan, snapshot.decisions),
        as_of=reference_day,
    )
    for row in (*report["mismatches"], *report["unverified"]):
        row["booking_basis"] = _booking_basis(booking.get(row["tournament_id"]))
    names = {str(item).strip() for item in accepted} - {""}
    open_mismatches = [row for row in report["mismatches"] if row["id"] not in names]
    accepted_mismatches = [row for row in report["mismatches"] if row["id"] in names]
    status = report["status"]
    if status == STATUS_MISMATCH and not open_mismatches:
        status = STATUS_NOT_PROVEN
    return {
        "schema_version": CALENDAR_AGREEMENT_SCHEMA_VERSION,
        "season": season,
        "canonical_state_revision": audit["canonical_state_revision"],
        "as_of": audit["as_of"],
        "evidence_origin": audit["evidence_origin"],
        "last_publication_id": str((baseline or {}).get("publication_id") or "") or None,
        "changes_since_publication": None if published is None else _changes(
            published, effective_projection_from_canonical_schedule(snapshot.schedule, snapshot.decisions)
        ),
        **report,
        "status": status,
        "exit_code": _EXIT_CODES[status],
        "mismatches": open_mismatches,
        "accepted_mismatches": accepted_mismatches,
        "calendars_read": {
            source["club"]: min((str(row.get("last_scraped_at") or "") for row in source["provenance"]), default="")
            for source in audit["sources"]
        },
    }


def _booking_basis(row: Mapping[str, Any] | None) -> dict[str, str] | None:
    """The recorded confirmation that a tournament rests on when no calendar event proves it."""

    evidence = (row or {}).get("accepted_evidence")
    if not isinstance(evidence, Mapping):
        return None
    return {
        "authority": str((row or {}).get("authority") or ""),
        **{key: str(evidence.get(key) or "") for key in ("accepted_at", "accepted_by", "reference", "note")},
    }


def _changes(
    published: Mapping[str, Mapping[str, Any]], current: Mapping[str, Mapping[str, Any]]
) -> dict[str, Any]:
    """What a publication of the current season would change, by tournament id."""

    delta = diff_tournament_projection(published, current)
    fields = {str(entry["tournament_id"]): entry["fields"] for entry in delta["field_changes"]}
    return {
        "published_tournament_count": len(published),
        "current_tournament_count": len(current),
        "published_cancelled_count": sum(1 for row in published.values() if row.get("cancelled")),
        "current_cancelled_count": sum(1 for row in current.values() if row.get("cancelled")),
        "added": sorted(delta["added_tournament_ids"]),
        "removed": sorted(delta["removed_tournament_ids"]),
        "changed": dict(sorted(fields.items())),
        "schema_errors": delta["schema_errors"],
    }


__all__ = ["CALENDAR_AGREEMENT_SCHEMA_VERSION", "season_calendar_agreement"]
