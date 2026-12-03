"""Calendar-window evidence for slot discovery; no schedule feasibility policy.

The search horizon is explicit, not a claim about arena opening hours. Busy
intervals of every classification split windows: movable ice is not free ice.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping

from tournament_scheduler.booking.candidate_weekends import season_weekend_dates
from tournament_scheduler.clubs.registry import club_for_source_name
from tournament_scheduler.booking.calendar_availability import CalendarAvailability, interval_availability


def minutes(value: str) -> int:
    parsed = datetime.strptime(value, "%H:%M")
    return parsed.hour * 60 + parsed.minute


def clock(value: int) -> str:
    return f"{value // 60:02d}:{value % 60:02d}"


def calendar_windows(problem: Mapping[str, Any], host: str, start: str, end: str) -> list[dict[str, Any]]:
    """Every positive gap, including gaps too short for the requested tournament."""
    lower, upper = minutes(start), minutes(end)
    if upper <= lower:
        raise ValueError("Window end must be after window start on the same day")
    result = []
    for day in season_weekend_dates(problem):
        busy = []
        for item in (problem.get("club_busy_intervals") or {}).get(host, []):
            if str(item.get("date")) != day.isoformat():
                continue
            if interval_availability(item) == CalendarAvailability.FREE:
                continue
            left, right = max(lower, minutes(item["start"])), min(upper, minutes(item["end"]))
            if right > left:
                busy.append((left, right))
        cursor = lower
        for left, right in sorted(busy):
            if left > cursor:
                result.append(_window(day.isoformat(), cursor, left))
            cursor = max(cursor, right)
        if cursor < upper:
            result.append(_window(day.isoformat(), cursor, upper))
    return result


def _window(day: str, start: int, end: int) -> dict[str, Any]:
    return {"date": day, "free_interval": {"start": clock(start), "end": clock(end)}, "minutes": end - start}


def calendar_evidence(schedule: Mapping[str, Any], host: str, problem: Mapping[str, Any]) -> dict[str, Any]:
    context = schedule.get("verification_context") or {}
    evidence = context.get("calendar_evidence") or {}
    sources = [item for item in evidence.get("sources") or [] if club_for_source_name(str(item.get("name") or "")) == host or item.get("club") == host]
    # A scoped refresh of another club must not make this host's evidence
    # appear younger. Source timestamps are the authority for its age.
    timestamps = [str(item["fetched_at"]) for item in sources if item.get("fetched_at")]
    captured = min(timestamps) if timestamps else None
    age = None
    if captured:
        try:
            timestamp = datetime.fromisoformat(captured.replace("Z", "+00:00"))
            if timestamp.tzinfo is not None:
                age = max(0, int((datetime.now(timezone.utc) - timestamp).total_seconds()))
        except ValueError:
            pass
    return {
        "calendar_status": (problem.get("club_calendar_status") or {}).get(host, "unknown"),
        "refreshed_at": captured,
        "age_seconds": age,
        "sources": sources,
        "calendar_fingerprint": evidence.get("calendar_fingerprint"),
        "basis": "effective_promoted_verification_context",
    }
