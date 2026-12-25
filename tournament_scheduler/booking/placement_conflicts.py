"""Which host-calendar events overlap one tournament's exact placement.

The verifier decides *whether* a placement collides. This reader only explains a
collision it reported: the exact occupied interval and the overlapping events,
using the verifier's own interval, resource-footprint and booking-association
primitives, so the explanation cannot describe a different placement.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any, Mapping

from tournament_scheduler.booking.calendar_associations import associated_tournament_for_event
from tournament_scheduler.booking.calendar_availability import CalendarAvailability, interval_availability
from tournament_scheduler.booking.interval_facts import event_fingerprint, tournament_occupancy_interval_facts

FIXED = CalendarAvailability.FIXED_BUSY
MOVABLE = CalendarAvailability.MOVABLE_BUSY


def _time_to_minutes(value: str) -> int:
    from tournament_scheduler.planning.contract import _time_to_minutes as parse_clock  # avoids an import cycle

    return parse_clock(value)


def exact_placement(tournament: Mapping[str, Any], problem: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Return the exact occupied placement, or ``None`` when any part of it is unknown."""

    if tournament.get("cancelled") or not tournament.get("host_club") or not tournament.get("arena"):
        return None
    facts = tournament_occupancy_interval_facts(tournament, problem)
    if not facts["date"] or not facts["end_time"]:
        return None
    return {
        "date": facts["date"],
        "start_time": facts["start_time"],
        "end_time": facts["end_time"],
        "minutes": int(facts["duration_minutes"]),
        "host_club": str(tournament["host_club"]),
        "arena": str(tournament["arena"]),
    }


def overlapping_calendar_events(
    tournament_id: str,
    placement: Mapping[str, Any],
    problem: Mapping[str, Any] | None,
    plan: Mapping[str, Any] | None = None,
    *,
    availability: CalendarAvailability = FIXED,
) -> list[dict[str, str]]:
    """Return the overlapping events of one availability class, excluding the tournament's own accepted event."""

    from tournament_scheduler.planning.club_profile_contract import filter_intervals_by_footprint
    from tournament_scheduler.planning.contract import apply_calendar_interpretations

    club = str(placement["host_club"])
    start = _time_to_minutes(str(placement["start_time"]))
    end = start + int(placement["minutes"])
    intervals = apply_calendar_interpretations(
        (problem or {}).get("club_busy_intervals") or {}, (plan or {}).get("calendar_interpretations")
    )
    events = []
    for entry in filter_intervals_by_footprint(intervals, club, date.fromisoformat(str(placement["date"]))):
        if interval_availability(entry) != availability:
            continue
        try:
            busy_start, busy_end = _time_to_minutes(entry["start"]), _time_to_minutes(entry["end"])
        except (KeyError, ValueError):
            continue
        if not (start < busy_end and busy_start < end):
            continue
        event = {**entry, "club": club}
        event["fingerprint"] = event_fingerprint(event)
        owner = associated_tournament_for_event(problem, event)
        if owner == tournament_id:
            continue
        found = {"start": str(entry["start"]), "end": str(entry["end"]), "title": str(entry.get("calendar_event") or "")}
        events.append({**found, "owner_tournament_id": owner} if owner else found)
    return events


def is_own_booking_event(event: Mapping[str, str], placement: Mapping[str, Any], age_group: str) -> bool:
    """Whether an event in a *confirmed* booking's slot is that booking itself.

    Clubs publish one tournament as several entries (the round, the participating
    clubs, the changing rooms). They fill exactly the booked interval, or lie
    inside it and name the age group. Anything else may be somebody else's ice.
    """

    if event.get("owner_tournament_id"):
        return False
    start, end = _time_to_minutes(event["start"]), _time_to_minutes(event["end"])
    booked_start = _time_to_minutes(str(placement["start_time"]))
    booked_end = booked_start + int(placement["minutes"])
    if (start, end) == (booked_start, booked_end):
        return True
    named = re.search(rf"(?<!\w){re.escape(age_group)}(?!\w)", event["title"], re.IGNORECASE)
    return bool(age_group and named) and booked_start <= start and end <= booked_end


__all__ = ["FIXED", "MOVABLE", "exact_placement", "is_own_booking_event", "overlapping_calendar_events"]
