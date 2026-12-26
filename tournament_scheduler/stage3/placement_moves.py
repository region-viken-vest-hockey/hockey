"""Host and start-time moves for one tournament."""

from __future__ import annotations

import random
from datetime import date
from typing import Any, Dict, List, Mapping, Optional, Tuple

from tournament_scheduler.hosting.representation import clubs_represent_same_club
from tournament_scheduler.planning.contract import external_calendar_conflict
from tournament_scheduler.stage3.search_slots import SearchSlot
from tournament_scheduler.stage3.search_state import SearchState
from tournament_scheduler.utils.slot_finder import parse_time


# Fixed candidate start times for the move_slots search.
# The planning_problem contract does not carry per-time-of-day calendar
# evidence (only per-club/per-date club_busy_dates), so this move can only
# search a bounded set of plausible windows and rely on interval-overlap
# checks against sibling tournaments -- it cannot verify a candidate time
# against a host's real external bookings the way scheduler.find_arena_slot_for_date
# does. Mirrors the slot_finder default search window (10:00-15:30).
SLOT_TIME_CANDIDATES: Tuple[str, ...] = (
    "10:00", "10:30", "11:00", "11:30", "12:00",
    "12:30", "13:00", "13:30", "14:00", "14:30", "15:00",
)


def _time_to_minutes(time_str: str) -> int:
    t = parse_time(time_str)
    return t.hour * 60 + t.minute


def _interval_overlaps(
    slots: List[SearchSlot],
    index: int,
    arena: Optional[str],
    check_date: date,
    start_time: Optional[str],
    duration_minutes: int,
    state: Optional[SearchState] = None,
) -> bool:
    """True if (arena, check_date, [start_time, start_time+duration)) overlaps
    any other slot's own arena/date/time interval.

    Shared by :func:`host_move_is_valid` and :func:`start_time_move_is_valid` -- both moves change one of arena/host/start_time for a
    single slot and need the same hard "no two tournaments occupy the same
    hall at overlapping times" check the deterministic verifier
    (``planning.contract.verify_candidate`` via ``arena_conflicts``) already
    enforces at the end of a search.

    When *state* is given, only the small bucket of slots
    already sharing this exact (arena, date) is scanned -- typically one or
    two tournaments -- instead of every slot in the season.
    """
    if not arena or not start_time or duration_minutes <= 0:
        return False
    new_start = _time_to_minutes(start_time)
    new_end = new_start + duration_minutes
    candidates = state.arena_bucket(arena, check_date) if state is not None else range(len(slots))
    for i in candidates:
        if i == index:
            continue
        other = slots[i]
        if state is None and (other.arena != arena or other.date != check_date):
            continue
        if not other.start_time or other.duration_minutes <= 0:
            continue
        other_start = _time_to_minutes(other.start_time)
        other_end = other_start + other.duration_minutes
        if new_start < other_end and other_start < new_end:
            return True
    return False


def propose_host_move(slots: List[SearchSlot], rng: random.Random) -> Optional[Tuple[int, str]]:
    """Pick a slot and an alternative host among its own participating clubs.

    Restricted to clubs already fielding a team in *this* tournament (a
    deterministic fact from the candidate itself, mirroring the existing
    "a host must field a team in the age group it hosts" hard invariant) --
    this is a hosting-fairness/travel move ("prefer a different host this
    weekend"), not a search over every club in the roster.
    """
    eligible: List[int] = []
    for index, slot in enumerate(slots):
        clubs = {identity[0] for identity in slot.team_ids}
        if len(clubs - {slot.host_club}) > 0:
            eligible.append(index)
    if not eligible:
        return None
    index = rng.choice(eligible)
    slot = slots[index]
    candidate_hosts = sorted({identity[0] for identity in slot.team_ids} - {slot.host_club})
    return index, rng.choice(candidate_hosts)


def host_move_is_valid(
    slots: List[SearchSlot],
    index: int,
    new_host: str,
    club_arenas: Dict[str, str],
    club_calendar_status: Dict[str, str],
    state: Optional[SearchState] = None,
    club_busy_intervals: Optional[Mapping[str, List[Dict[str, str]]]] = None,
    problem: Optional[Dict[str, Any]] = None,
    host_eligibility_cache: Optional[Dict[Tuple[str, str], bool]] = None,
) -> bool:
    # A club with no trustworthy calendar evidence this run
    # must never be handed hosting duty by the search either.
    if club_calendar_status and club_calendar_status.get(new_host, "unknown") != "known":
        return False
    new_arena = club_arenas.get(new_host)
    if not new_arena:
        return False
    slot = slots[index]
    if _interval_overlaps(slots, index, new_arena, slot.date, slot.start_time, slot.duration_minutes, state):
        return False
    # A "known" status only proves the club was scraped this
    # run, not that this exact date/time is free -- check the new host's
    # real busy intervals too, not just sibling-candidate collisions.
    # A host move must always land on a club represented by
    # this tournament's own participants -- unlike the swap guard, there is
    # no "host has no eligible team anywhere in the roster" exception here,
    # because a host move actively chooses a new host and must be derivable
    # from the participants actually in this slot, not from roster-wide
    # eligibility.
    return not external_calendar_conflict(
        club_busy_intervals, new_host, slot.date, slot.start_time, slot.duration_minutes
    ) and any(clubs_represent_same_club(tid[0], new_host) for tid in slot.team_ids)


def propose_start_time_move(slots: List[SearchSlot], rng: random.Random) -> Optional[Tuple[int, str]]:
    """Pick a slot and an alternative start time from the fixed candidate window."""
    eligible = [i for i, slot in enumerate(slots) if slot.duration_minutes > 0]
    if not eligible:
        return None
    index = rng.choice(eligible)
    current = slots[index].start_time
    candidates = [t for t in SLOT_TIME_CANDIDATES if t != current]
    if not candidates:
        return None
    return index, rng.choice(candidates)


def start_time_move_is_valid(
    slots: List[SearchSlot],
    index: int,
    new_time: str,
    state: Optional[SearchState] = None,
    club_busy_intervals: Optional[Mapping[str, List[Dict[str, str]]]] = None,
) -> bool:
    slot = slots[index]
    if _interval_overlaps(slots, index, slot.arena, slot.date, new_time, slot.duration_minutes, state):
        return False
    # Also reject a new time that collides with the host's
    # own real external booking on this date, not just sibling candidates.
    return not external_calendar_conflict(
        club_busy_intervals, slot.host_club, slot.date, new_time, slot.duration_minutes
    )
