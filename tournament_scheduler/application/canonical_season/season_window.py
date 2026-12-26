"""Refuse a date decision that this season can never act on.

A ban or a team request outside the season, or for days already past, changes nothing,
yet it is recorded and reported as satisfied. A mistyped year would then look like a
request that was dealt with.
"""

from __future__ import annotations

from typing import Any, Mapping

from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError

from . import played_lock


def season_window(schedule: Mapping[str, Any]) -> tuple[str, str] | None:
    """Return the first and last ISO day of the season, or ``None`` when it states no window."""

    plan = schedule.get("plan") or {}
    problem = (schedule.get("verification_context") or {}).get("problem") or {}
    starts = [str(source["start_date"])[:10] for source in (plan, problem) if source.get("start_date")]
    ends = [str(source["end_date"])[:10] for source in (plan, problem) if source.get("end_date")]
    return (min(starts), max(ends)) if starts and ends else None


def require_within_season(schedule: Mapping[str, Any], first: str | None, last: str | None, what: str) -> None:
    """Refuse *what* unless at least one of its days, first to last, is in the season and not past."""

    window = season_window(schedule)
    if window is None or not (first or last):
        return
    first_day, last_day = str(first or last), str(last or first)
    if last_day < window[0] or first_day > window[1]:
        days = first_day if first_day == last_day else f"{first_day} to {last_day}"
        raise SeasonStateError(
            f"Refusing {what}: {days} is outside the season {window[0]} to {window[1]} and would have no effect"
        )
    if last and last_day < played_lock.current_day().isoformat():
        raise SeasonStateError(f"Refusing {what}: {last_day} is already past, so it can no longer have an effect")


__all__ = ["require_within_season", "season_window"]
