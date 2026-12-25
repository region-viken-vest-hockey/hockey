"""Operator-facing evidence for placements that fail calendar normalization.

:mod:`tournament_scheduler.placement.normalization` decides *whether* a
placement collides with a fixed external calendar interval. This module only
names the events behind that decision, so a refused canonical export (and the
``season normalize-placements --dry-run`` diagnostic) can tell the operator
which event to compare with which tournament. It never decides that an event is
the tournament's own booking: overlap alone is not confirmation.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Optional

from tournament_scheduler.booking.calendar_bookings import event_fingerprint
from tournament_scheduler.placement.normalization import (
    REASON_FIXED_EXTERNAL_CONFLICT,
    _busy_intervals,
    placement_conflict_with,
    placement_interval,
)

RUNBOOK = ".agents/commands/rvv-miniputt/season/calendar-conflicts.md"


def _conflicting_events(
    tournament: Mapping[str, Any],
    problem: Optional[Mapping[str, Any]],
    busy: Mapping[str, Any],
) -> list[dict[str, str]]:
    interval = placement_interval(tournament, problem)
    if interval is None or not interval.host_club:
        return []
    host = interval.host_club
    events: list[dict[str, str]] = []
    for entry in busy.get(host) or []:
        if not placement_conflict_with({host: [entry]}, interval, tournament, problem):
            continue
        events.append(
            {
                "title": str(entry.get("calendar_event") or entry.get("title") or ""),
                "start": str(entry.get("start") or ""),
                "end": str(entry.get("end") or ""),
                "event_fingerprint": event_fingerprint({**entry, "club": host}),
            }
        )
    return sorted(events, key=lambda event: (event["start"], event["end"], event["title"]))


def describe_unplaced(
    plan: Mapping[str, Any],
    problem: Optional[Mapping[str, Any]],
    unplaced: Iterable[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Describe each entry of a normalization report's ``unplaced`` list.

    *plan* must be the plan before normalization, which still holds the
    tournaments. ``conflicting_events`` is empty for a tournament that is
    unplaced for another reason than a fixed calendar interval.
    """
    by_id = {str(t.get("id") or ""): t for t in plan.get("tournaments") or [] if isinstance(t, Mapping)}
    busy = _busy_intervals(problem, plan)
    described: list[dict[str, Any]] = []
    for entry in unplaced:
        tournament = by_id.get(str(entry.get("tournament_id") or ""), {})
        interval = placement_interval(tournament, problem)
        reason = str(entry.get("reason") or "")
        described.append(
            {
                "tournament_id": str(entry.get("tournament_id") or ""),
                "reason": reason,
                "age_group": str(tournament.get("age_group") or ""),
                "host_club": str(tournament.get("host_club") or ""),
                "arena": str(tournament.get("arena") or ""),
                "date": str(tournament.get("date") or ""),
                "start": interval.start.strftime("%H:%M") if interval else "",
                "end": interval.end.strftime("%H:%M") if interval else "",
                "conflicting_events": (
                    _conflicting_events(tournament, problem, busy)
                    if reason == REASON_FIXED_EXTERNAL_CONFLICT
                    else []
                ),
            }
        )
    return described


def conflict_lines(conflicts: Iterable[Mapping[str, Any]]) -> list[str]:
    """Render :func:`describe_unplaced` entries as plain text lines."""
    lines: list[str] = []
    for item in conflicts:
        window = f"{item['start']}-{item['end']}" if item["start"] else "no concrete time"
        lines.append(
            f"- {item['tournament_id']}: {item['age_group']}, {item['host_club']}, "
            f"{item['arena']}, {item['date']} {window} ({item['reason']})"
        )
        for event in item["conflicting_events"]:
            lines.append(
                f"    overlaps '{event['title']}' {event['start']}-{event['end']}, "
                f"event fingerprint {event['event_fingerprint']}"
            )
    return lines


def refusal_summary(conflicts: list[dict[str, Any]], *, sealed: bool) -> str:
    """Explain a refused canonical export and name the supported commands."""
    lines = [
        f"Refusing canonical season export: {len(conflicts)} tournament(s) conflict with "
        "fixed external calendar intervals or lack a concrete slot, and would be demoted from the export.",
        *conflict_lines(conflicts),
        "Run season follow-calendar first: it adopts the calendar's time wherever that is unambiguous. "
        "Resolve what is left with an explicit canonical decision. "
        "Overlap alone does not show that an event is the tournament's booking.",
        "1. The event is the tournament's own booking: season confirm-calendar-booking",
        "2. The club confirmed the slot by other means: season booking-set, then season approve",
        "3. The clash is genuine: season move --dry-run, then season move, then confirm the new slot",
        "4. No slot is available: cancel it with season preview --operation batch, then season batch",
    ]
    if sealed:
        lines.append("The season is published_sealed, so season normalize-placements cannot clear these conflicts.")
    lines.append(f"Exact commands: {RUNBOOK}. Then run season blockers and season export again.")
    return "\n".join(lines)


__all__ = ["RUNBOOK", "conflict_lines", "describe_unplaced", "refusal_summary"]
