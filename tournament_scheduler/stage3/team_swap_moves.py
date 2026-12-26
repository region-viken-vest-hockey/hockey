"""Team swaps between two tournaments of one age group."""

from __future__ import annotations

import random
from typing import Any, Dict, List, Optional, Tuple

from tournament_scheduler.hosting.representation import swap_breaks_host_representation
from tournament_scheduler.planning.contract import HARD_MAX_CLUB_TEAMS_PER_TOURNAMENT
from tournament_scheduler.stage3.search_slots import SearchSlot
from tournament_scheduler.stage3.search_state import SearchState


def propose_team_swap(
    slots: List[SearchSlot], rng: random.Random, by_age_group: Optional[Dict[str, List[int]]] = None
) -> Optional[Tuple[int, int, int, int]]:
    """Pick a random pair of (slot_index, team_position) to swap.

    Returns ``None`` when no swap is possible (e.g. a single-tournament age
    group). Only considers swaps between two *different* tournaments in the
    same age group, since participation targets and roster sizes are only
    meaningful to preserve within an age group.

    *by_age_group* lets a caller doing many proposals
    in a row (:func:`optimize_candidate`'s search loop) pass in the
    slot-index-by-age-group grouping once -- which slot belongs to which age
    group, and whether it has any teams, never changes over the course of a
    team-swap/date-swap search, only *which* teams occupy a slot does -- so
    rebuilding it from a full scan of *slots* on every step is pure waste.
    Rebuilt from *slots* when omitted, preserving the original standalone
    behavior for other callers (e.g. :func:`_search_group_bounded`).
    """
    if by_age_group is None:
        by_age_group = {}
        for index, slot in enumerate(slots):
            if slot.team_ids:
                by_age_group.setdefault(slot.age_group, []).append(index)

    candidates = [indices for indices in by_age_group.values() if len(indices) >= 2]
    if not candidates:
        return None
    indices = rng.choice(candidates)
    slot_a, slot_b = rng.sample(indices, 2)
    pos_a = rng.randrange(len(slots[slot_a].team_ids))
    pos_b = rng.randrange(len(slots[slot_b].team_ids))
    return slot_a, pos_a, slot_b, pos_b


def team_swap_is_valid(
    slots: List[SearchSlot],
    slot_a: int,
    pos_a: int,
    slot_b: int,
    pos_b: int,
    state: Optional[SearchState] = None,
    problem: Optional[Dict[str, Any]] = None,
    host_eligibility_cache: Optional[Dict[Tuple[str, str], bool]] = None,
) -> bool:
    a, b = slots[slot_a], slots[slot_b]
    team_a = a.team_ids[pos_a]
    team_b = b.team_ids[pos_b]
    if team_a == team_b:
        return False
    # Neither team may end up appearing twice in its new tournament.
    if team_a in b.team_ids or team_b in a.team_ids:
        return False
    # A move that would push 4+ teams from one club into one
    # tournament is illegal outright and must be rejected before scoring --
    # the steep `same_club_excess_over_2` objective weight only discourages
    # a 2 -> 3 move, it does not forbid 3 -> 4+.
    new_a_club_count = sum(
        1 for i, tid in enumerate(a.team_ids) if i != pos_a and tid[0] == team_b[0]
    ) + 1
    if new_a_club_count > HARD_MAX_CLUB_TEAMS_PER_TOURNAMENT:
        return False
    new_b_club_count = sum(
        1 for i, tid in enumerate(b.team_ids) if i != pos_b and tid[0] == team_a[0]
    ) + 1
    if new_b_club_count > HARD_MAX_CLUB_TEAMS_PER_TOURNAMENT:
        return False
    # Neither team may end up double-booked on the other tournament's date.
    if a.date != b.date:
        if state is not None:
            # O(1) index lookups instead of scanning every
            # other slot for a date collision -- team_a/team_b's own current
            # participation dates already include any other tournament they
            # play on the target date, if one exists.
            if state.has_team_on_date(team_a, b.date):
                return False
            if state.has_team_on_date(team_b, a.date):
                return False
        else:
            for slot in slots:
                if slot is a or slot is b:
                    continue
                if slot.date == b.date and team_a in slot.team_ids:
                    return False
                if slot.date == a.date and team_b in slot.team_ids:
                    return False
    return not any(
        swap_breaks_host_representation(s.host_club, s.age_group, s.team_ids, out, inc, problem, host_eligibility_cache)
        for s, out, inc in ((a, team_a, team_b), (b, team_b, team_a))
    )


def apply_team_swap(slots: List[SearchSlot], slot_a: int, pos_a: int, slot_b: int, pos_b: int) -> None:
    a, b = slots[slot_a], slots[slot_b]
    a.team_ids[pos_a], b.team_ids[pos_b] = b.team_ids[pos_b], a.team_ids[pos_a]
    a.changed = True
    b.changed = True
