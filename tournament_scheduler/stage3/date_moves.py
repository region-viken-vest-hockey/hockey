"""Date swaps and moves to a new date within the same half."""

from __future__ import annotations

import random
from datetime import date, timedelta
from typing import Any, Dict, List, Mapping, Optional, Tuple

from tournament_scheduler.planning import half as planning_half
from tournament_scheduler.planning.contract import _parse_date, external_calendar_conflict
from tournament_scheduler.planning.date_policy import problem_forbidden_dates
from tournament_scheduler.stage3.search_slots import SearchSlot
from tournament_scheduler.stage3.search_state import SearchState


def propose_date_swap(
    slots: List[SearchSlot], rng: random.Random, by_age_group: Optional[Dict[str, List[int]]] = None
) -> Optional[Tuple[int, int]]:
    """Pick two same-age-group slots with different dates to swap dates between.

    Only the ``date`` moves; each slot keeps its own arena, host and teams,
    so this move never changes opponent pairings or same-club clustering —
    it only reshuffles *when* a tournament happens, which is what turnaround
    spacing depends on.

    *by_age_group*: same precomputed-once grouping as
    :func:`propose_team_swap` -- slot-to-age-group membership is static
    across a search, so a caller doing repeated proposals should pass it in
    rather than rebuilding it from a full scan of *slots* every step.
    """
    if by_age_group is None:
        by_age_group = {}
        for index, slot in enumerate(slots):
            by_age_group.setdefault(slot.age_group, []).append(index)

    candidates = [indices for indices in by_age_group.values() if len(indices) >= 2]
    if not candidates:
        return None
    indices = rng.choice(candidates)
    slot_a, slot_b = rng.sample(indices, 2)
    if slots[slot_a].date == slots[slot_b].date:
        return None
    return slot_a, slot_b


def date_swap_is_valid(
    slots: List[SearchSlot],
    slot_a: int,
    slot_b: int,
    state: Optional[SearchState] = None,
    club_busy_intervals: Optional[Mapping[str, List[Dict[str, str]]]] = None,
    split_date: Optional[date] = None,
    allow_cross_half_moves: bool = False,
    problem: Optional[Dict[str, Any]] = None,
) -> bool:
    a, b = slots[slot_a], slots[slot_b]
    new_a_date, new_b_date = b.date, a.date

    # Canonical date-admissibility: a swap moves each tournament onto the
    # other's date, so neither may land on an excluded holiday or operator
    # banned date.
    if problem_forbidden_dates(problem):
        excluded = problem_forbidden_dates(problem)
        if new_a_date in excluded or new_b_date in excluded:
            return False

    # A date swap is a date *move* for both slots (each ends up
    # on the other's date) -- reject it if that would carry either
    # tournament across the Christmas boundary. Cross-half movement must be
    # an explicit policy override (`problem["allow_cross_half_moves"]`), not
    # a side effect of the optimizer chasing a better score.
    if split_date is not None and not allow_cross_half_moves:
        if planning_half.tournament_half(a.date, split_date) != planning_half.tournament_half(b.date, split_date):
            return False

    # A date swap keeps each tournament's own host/arena, but
    # moving it to the other tournament's date can still walk it into a real
    # external booking that the sibling-slot-only checks below can't see.
    if external_calendar_conflict(club_busy_intervals, a.host_club, new_a_date, a.start_time, a.duration_minutes):
        return False
    if external_calendar_conflict(club_busy_intervals, b.host_club, new_b_date, b.start_time, b.duration_minutes):
        return False

    if state is not None:
        # Arena-bucket + per-team-date-index lookups instead
        # of scanning every other slot in the season.
        occupants_a = state.arena_bucket(a.arena, new_a_date) - {slot_a, slot_b}
        if a.arena and occupants_a:
            return False
        occupants_b = state.arena_bucket(b.arena, new_b_date) - {slot_a, slot_b}
        if b.arena and occupants_b:
            return False
        # A team that happens to play in *both* a and b (roster membership
        # is unchanged by a date swap) still ends up on the same two dates
        # either way -- exclude b's/a's own membership from the collision
        # check, matching the original "skip slot a/b themselves" scan.
        if any(
            state.has_team_on_date(team, new_a_date) and team not in b.team_ids
            for team in a.team_ids
        ):
            return False
        if any(
            state.has_team_on_date(team, new_b_date) and team not in a.team_ids
            for team in b.team_ids
        ):
            return False
        return True

    for slot in slots:
        if slot is a or slot is b:
            continue
        # No other tournament may already occupy the same arena on the date
        # a slot is moving to.
        if a.arena and slot.arena == a.arena and slot.date == new_a_date:
            return False
        if b.arena and slot.arena == b.arena and slot.date == new_b_date:
            return False
        # No team from the moving slot may already be scheduled elsewhere
        # (same age group) on the date it's moving to.
        if slot.age_group == a.age_group and slot.date == new_a_date:
            if any(team in slot.team_ids for team in a.team_ids):
                return False
        if slot.age_group == b.age_group and slot.date == new_b_date:
            if any(team in slot.team_ids for team in b.team_ids):
                return False
    return True


def apply_date_swap(slots: List[SearchSlot], slot_a: int, slot_b: int) -> None:
    a, b = slots[slot_a], slots[slot_b]
    a.date, b.date = b.date, a.date
    a.date_changed = True
    b.date_changed = True


def propose_date_move(
    slots: List[SearchSlot],
    rng: random.Random,
    problem: Optional[Dict[str, Any]],
    split_date: Optional[date],
) -> Optional[Tuple[int, date]]:
    """Propose moving one slot to a genuinely new date within its own half.

    Unlike :func:`propose_date_swap` (which only reshuffles dates
    already in use by two existing slots), this draws a candidate date from
    the full planning window (``problem["start_date"]..["end_date"]``),
    restricted to the same side of *split_date* as the slot's current date
    -- "first safe expansion": consider verified alternative
    dates for the same host/arena inside the same half, rather than moving a
    tournament across the Christmas boundary.
    """
    if not slots or not problem:
        return None
    window_start = _parse_date(problem.get("start_date"))
    window_end = _parse_date(problem.get("end_date"))
    if window_start is None or window_end is None:
        return None

    index = rng.randrange(len(slots))
    slot = slots[index]
    current_half = planning_half.tournament_half(slot.date, split_date)
    if split_date is None:
        half_start, half_end = window_start, window_end
    elif current_half == "before_christmas":
        half_start, half_end = window_start, split_date - timedelta(days=1)
    else:
        half_start, half_end = split_date, window_end

    span = (half_end - half_start).days
    if span <= 0:
        return None
    new_date = half_start + timedelta(days=rng.randrange(span + 1))
    if new_date == slot.date:
        return None
    if new_date in problem_forbidden_dates(problem):
        # An excluded holiday or operator banned date is never a legal
        # relocation target; skip it here so the local search does not waste
        # proposals on a date the independent verifier would reject anyway.
        return None
    return index, new_date


def date_move_is_valid(
    slots: List[SearchSlot],
    index: int,
    new_date: date,
    state: Optional[SearchState] = None,
    club_busy_intervals: Optional[Mapping[str, List[Dict[str, str]]]] = None,
    problem: Optional[Dict[str, Any]] = None,
) -> bool:
    slot = slots[index]

    if new_date in problem_forbidden_dates(problem):
        return False

    if external_calendar_conflict(
        club_busy_intervals, slot.host_club, new_date, slot.start_time, slot.duration_minutes
    ):
        return False

    if state is not None:
        occupants = state.arena_bucket(slot.arena, new_date) - {index}
        if slot.arena and occupants:
            return False
        if any(state.has_team_on_date(team, new_date) for team in slot.team_ids):
            return False
        return True

    for other_index, other in enumerate(slots):
        if other_index == index:
            continue
        if slot.arena and other.arena == slot.arena and other.date == new_date:
            return False
        if other.age_group == slot.age_group and other.date == new_date:
            if any(team in other.team_ids for team in slot.team_ids):
                return False
    return True
