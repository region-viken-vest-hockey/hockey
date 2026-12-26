"""Free-gap geometry for slot discovery; not feasibility, not evidence policy.

The daily horizon is an explicit search bound, not arena opening hours. Any busy
interval, whatever its classification, splits a gap: movable ice is not free ice.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping

from tournament_scheduler.booking.calendar_availability import CalendarAvailability, interval_availability
from tournament_scheduler.booking.candidate_weekends import season_weekend_dates


def minutes(value: str) -> int:
    """Minutes after midnight. A calendar can end an event at 24:00, which is no clock time."""
    if value == "24:00":
        return 24 * 60
    parsed = datetime.strptime(value, "%H:%M")
    return parsed.hour * 60 + parsed.minute


def clock(value: int) -> str:
    return f"{value // 60:02d}:{value % 60:02d}"


def calendar_windows(
    problem: Mapping[str, Any], host: str, start: str, end: str
) -> tuple[list[dict[str, Any]], list[str]]:
    """Return every positive weekend gap in the horizon and the fully occupied days."""

    lower, upper = minutes(start), minutes(end)
    if upper <= lower:
        raise ValueError("Window end must be after window start on the same day")
    windows: list[dict[str, Any]] = []
    occupied: list[str] = []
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
        before = len(windows)
        cursor = lower
        for left, right in sorted(busy):
            if left > cursor:
                windows.append(_window(day.isoformat(), cursor, left))
            cursor = max(cursor, right)
        if cursor < upper:
            windows.append(_window(day.isoformat(), cursor, upper))
        if len(windows) == before:
            occupied.append(day.isoformat())
    return windows, occupied


def _window(day: str, start: int, end: int) -> dict[str, Any]:
    return {"date": day, "free_interval": {"start": clock(start), "end": clock(end)}, "minutes": end - start}
