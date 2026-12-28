"""Record a tournament the planner could not place as work left to do."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any, Dict, List, Tuple

from tournament_scheduler.placement.findings import unplaced_placement_finding_id
from tournament_scheduler.placement.planning_leftovers import RECORDED_BY_KEY, RECORDED_BY_PLANNER
from tournament_scheduler.planning.planner_counters import release_month

if TYPE_CHECKING:
    from tournament_scheduler.planning.season_planner import SeasonPlanner


def record_unresolved_placement(
    planner: SeasonPlanner,
    entry: Dict[str, Any],
    *,
    tournament_date: date,
    age_group: str,
    scheduled_age_groups_by_date: Dict[date, List[str]],
    collisions: List[Tuple[date, str, str]],
) -> None:
    """Record an unplaced obligation and release its per-date bookkeeping.

    A genuine slot-search failure must not leave the date looking used:
    the month-load count, the per-date age-group list and any overlap
    collision recorded for this slot at the top of the tournament loop
    were all committed before placement was known, so they are rolled
    back here. Every other piece of bookkeeping (team/day usage, grouping,
    opponent history, host counts, reservation) is committed only after a
    concrete placement, so it is never touched.
    """
    date_iso = str(entry.get("date") or tournament_date.isoformat())
    sequence = 1 + sum(
        1
        for existing in planner._unresolved_tournament_placements
        if str(existing.get("age_group") or "") == age_group
        and str(existing.get("date") or "") == date_iso
    )
    entry["id"] = unplaced_placement_finding_id(age_group, date_iso, sequence)
    entry[RECORDED_BY_KEY] = RECORDED_BY_PLANNER
    # Record which bounded search produced this exhaustion claim. A later
    # widening of the ladder makes this marker stale, so the obligation is
    # re-openable in canonical maintenance instead of inheriting an
    # out-of-date ``bounded_repair_exhausted``.
    if entry.get("bounded_repair_exhausted") and not entry.get("search_capability"):
        from tournament_scheduler.repair.unplaced_placement import (
            unplaced_placement_search_capability,
        )

        entry["search_capability"] = unplaced_placement_search_capability().to_dict()
    planner._unresolved_tournament_placements.append(entry)
    collisions[:] = [
        item
        for item in collisions
        if not (item[0] == tournament_date and item[1] == age_group)
    ]
    release_date(planner, tournament_date, age_group, scheduled_age_groups_by_date)


def release_date(
    planner: SeasonPlanner,
    tournament_date: date,
    age_group: str,
    scheduled_age_groups_by_date: Dict[date, List[str]],
) -> None:
    """Take *age_group*'s tournament off *tournament_date* again."""
    release_month(planner, tournament_date)
    ages_on_date = scheduled_age_groups_by_date.get(tournament_date)
    if ages_on_date and age_group in ages_on_date:
        ages_on_date.remove(age_group)
