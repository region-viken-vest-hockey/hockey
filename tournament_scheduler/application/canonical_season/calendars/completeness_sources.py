"""Per-club source verdicts for the calendar completeness audit."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Mapping

from tournament_scheduler.booking.calendar_presence import calendar_publishes_tournament_bookings
from tournament_scheduler.booking.source_coverage import source_supports_date_coverage
from tournament_scheduler.clubs.registry import club_for_source_name
from tournament_scheduler.planning.completion import is_completed

from .status import calendar_source_rows, source_attention


def _configured_clubs(context: Mapping[str, Any]) -> set[str]:
    evidence = context.get("calendar_evidence") or {}
    policy = evidence.get("source_policy") or context.get("source_policy") or {}
    clubs: set[str] = set()
    for source in [*(policy.get("sources") or []), *(evidence.get("sources") or [])]:
        name = str(source.get("name") or "")
        clubs.add(str(source.get("club") or club_for_source_name(name) or name))
    return clubs - {""}


def completeness_source_reports(
    assessed: Mapping[str, Mapping[str, Any]],
    problem: Mapping[str, Any],
    context: Mapping[str, Any],
    plan: Mapping[str, Any],
    *,
    as_of: date,
    now: datetime,
) -> list[dict[str, Any]]:
    """Judge whether each club's calendar can prove that nothing is missing."""

    days = sorted(
        str(row.get("date") or "")
        for row in plan.get("tournaments") or []
        if row.get("date") and not row.get("cancelled") and not is_completed(row.get("date"), as_of)
    )
    window = {"start": max(days[0], as_of.isoformat()), "end": days[-1]} if days else None
    details = problem.get("club_source_integrity_details") or {}
    reports: list[dict[str, Any]] = []
    for club in sorted(set(assessed) | _configured_clubs(context) | set(problem.get("club_calendar_status") or {})):
        source = assessed.get(club)
        provenance = calendar_source_rows(context, club, now=now)
        blockers: list[str] = []
        for day in dict.fromkeys(window.values()) if window else ():
            blockers += source_supports_date_coverage(tournament={"date": day}, source=source, date_window_days=0)[1]
        blockers = list(dict.fromkeys(blockers))
        freshness = source_attention(provenance)
        if freshness:
            blockers.append("evidence_not_fresh")
        publishes = calendar_publishes_tournament_bookings(club)
        reports.append(
            {
                "club": club,
                "complete": not blockers,
                "blockers": blockers,
                "integrity_reasons": list((details.get(club) or {}).get("reasons") or []),
                "freshness": freshness,
                "status": (source or {}).get("status", "missing"),
                "source_integrity": (source or {}).get("source_integrity", "unknown"),
                "coverage_proven": bool((source or {}).get("coverage_proven")),
                "events_usable": bool((source or {}).get("event_evidence_usable")),
                "required_window": window,
                "requested_window": (source or {}).get("requested_window"),
                "observed_window": (source or {}).get("observed_window"),
                "event_count": int((source or {}).get("event_count") or 0),
                "calendar_publishes_tournaments": publishes,
                "provenance": provenance,
            }
        )
    return reports
