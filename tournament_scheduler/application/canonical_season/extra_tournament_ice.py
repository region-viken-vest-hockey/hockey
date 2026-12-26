"""Free ice at each host on each remaining weekend day, for the search for extra tournaments.

Only a calendar that is trusted and covers the day can show that ice is free. Any other host is
left out, unless the caller asks for those too; then the ice is marked as not confirmed. Every
busy interval counts, also ice that the club could move, and so does each tournament in the plan.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from datetime import date
from typing import Any

from tournament_scheduler.booking.calendar_date_support import COVERED, date_support, host_calendar_source
from tournament_scheduler.booking.interval_facts import tournament_occupancy_interval_facts
from tournament_scheduler.placement.extra_tournaments import FreeIce, HostDay
from tournament_scheduler.planning.date_policy import problem_forbidden_dates

from .slot_windows import calendar_windows, minutes

Window = tuple[int, int]


def free_ice(
    plan: Mapping[str, Any],
    problem: Mapping[str, Any],
    *,
    after: date,
    hosts: Iterable[str],
    window: tuple[str, str],
    include_unconfirmed: bool,
) -> tuple[dict[HostDay, FreeIce], list[str]]:
    """The free ice after *after*, and the hosts that were left out on some day for lack of evidence."""

    forbidden = set(problem_forbidden_dates(problem))
    taken = _planned(plan, problem)
    found: dict[HostDay, FreeIce] = {}
    left_out = set()
    for host in sorted(hosts):
        arena = str(problem["clubs"][host])
        source = host_calendar_source(problem, host)
        gaps: dict[str, list[Window]] = defaultdict(list)
        for row in calendar_windows(problem, host, *window)[0]:
            gap = row["free_interval"]
            gaps[row["date"]].append((minutes(gap["start"]), minutes(gap["end"])))
        for day_iso, windows in sorted(gaps.items()):
            day = date.fromisoformat(day_iso)
            if day <= after or day in forbidden:
                continue
            confirmed = date_support(source, day_iso)["state"] == COVERED
            if not confirmed and not include_unconfirmed:
                left_out.add(host)
                continue
            busy = taken[host, day_iso] + taken[arena, day_iso]
            free = tuple(part for gap in windows for part in _without(gap, busy))
            if free:
                found[host, day] = FreeIce(arena, free, confirmed)
    return found, sorted(left_out)


def _planned(plan: Mapping[str, Any], problem: Mapping[str, Any]) -> dict[tuple[str, str], list[Window]]:
    """Ice that the plan already uses, by host and by arena."""
    taken: dict[tuple[str, str], list[Window]] = defaultdict(list)
    for tournament in plan.get("tournaments") or []:
        if tournament.get("cancelled") or not tournament.get("start_time"):
            continue
        start = minutes(str(tournament["start_time"]))
        length = int(tournament_occupancy_interval_facts(tournament, problem)["duration_minutes"] or 0)
        for place in {str(tournament.get("host_club") or ""), str(tournament.get("arena") or "")}:
            taken[place, str(tournament.get("date") or "")].append((start, start + length))
    return taken


def _without(gap: Window, busy: Iterable[Window]) -> list[Window]:
    parts, cursor = [], gap[0]
    for left, right in sorted(busy):
        if cursor < min(left, gap[1]):
            parts.append((cursor, min(left, gap[1])))
        cursor = max(cursor, right)
    return [*parts, (cursor, gap[1])] if cursor < gap[1] else parts


__all__ = ["free_ice"]
