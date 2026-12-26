"""Proposals the local search can try: one function per kind of move.

Each function draws one candidate move, rejects it when it touches a locked
tournament or breaks a hard rule, and otherwise returns how to apply and undo
it. Scoring and acceptance belong to
:mod:`tournament_scheduler.stage3.annealing`.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

from tournament_scheduler.planning.contract import _parse_date
from tournament_scheduler.stage3.date_moves import (
    date_move_is_valid,
    date_swap_is_valid,
    propose_date_move,
    propose_date_swap,
)
from tournament_scheduler.stage3.placement_moves import (
    host_move_is_valid,
    propose_host_move,
    propose_start_time_move,
    start_time_move_is_valid,
)
from tournament_scheduler.stage3.search_objective import locked_slot_indices
from tournament_scheduler.stage3.search_state import SearchState
from tournament_scheduler.stage3.team_swap_moves import propose_team_swap, team_swap_is_valid


@dataclass(frozen=True)
class Move:
    """A legal proposal; both callables return the change in the objective."""

    apply: Callable[[], float]
    revert: Callable[[], float]


@dataclass
class MoveContext:
    """The live search state and the facts that decide which moves are legal."""

    state: SearchState
    rng: random.Random
    problem: Optional[Dict[str, Any]]
    club_arenas: Dict[str, str]
    club_calendar_status: Dict[str, str]
    club_busy_intervals: Dict[str, List[Dict[str, str]]]
    split_date: Optional[date]
    allow_cross_half_moves: bool
    placement_locked: Set[int]
    participants_locked: Set[int]
    # Which slots belong to which age group never changes during a search, so
    # both groupings are built once instead of on every proposal.
    team_slots_by_age_group: Dict[str, List[int]] = field(default_factory=dict)
    slots_by_age_group: Dict[str, List[int]] = field(default_factory=dict)
    # Memoized per (host_club, age_group).
    host_eligibility_cache: Dict[Tuple[str, str], bool] = field(default_factory=dict)

    @property
    def team_swaps_possible(self) -> bool:
        return any(len(indices) >= 2 for indices in self.team_slots_by_age_group.values())


def build_move_context(
    state: SearchState,
    rng: random.Random,
    problem: Optional[Dict[str, Any]],
    frozen_tournament_ids: Optional[Iterable[str]],
) -> MoveContext:
    facts = problem or {}
    placement_locked, participants_locked = locked_slot_indices(state.slots, problem)
    # A caller can freeze every tournament outside the neighborhood it is
    # allowed to change. Frozen slots join *both* lock sets so no move kind
    # (team swap, date, host or start time) can touch them; the search then
    # stays a candidate provider over an explicit subset instead of a
    # season-wide policy owner.
    if frozen_tournament_ids:
        frozen = {str(item) for item in frozen_tournament_ids}
        frozen_indices = {
            index for index, slot in enumerate(state.slots) if str(slot.tournament.get("id")) in frozen
        }
        placement_locked |= frozen_indices
        participants_locked |= frozen_indices
    context = MoveContext(
        state=state,
        rng=rng,
        problem=problem,
        club_arenas=dict(facts.get("clubs") or {}),
        club_calendar_status=dict(facts.get("club_calendar_status") or {}),
        club_busy_intervals=dict(facts.get("club_busy_intervals") or {}),
        split_date=_parse_date(facts.get("christmas_split_date")),
        allow_cross_half_moves=bool(facts.get("allow_cross_half_moves")),
        placement_locked=placement_locked,
        participants_locked=participants_locked,
    )
    for index, slot in enumerate(state.slots):
        context.slots_by_age_group.setdefault(slot.age_group, []).append(index)
        if slot.team_ids:
            context.team_slots_by_age_group.setdefault(slot.age_group, []).append(index)
    return context


def team_swap(context: MoveContext) -> Optional[Move]:
    state = context.state
    proposal = propose_team_swap(state.slots, context.rng, context.team_slots_by_age_group)
    if proposal is None:
        return None
    slot_a, pos_a, slot_b, pos_b = proposal
    if (
        slot_a in context.participants_locked
        or slot_b in context.participants_locked
        or not team_swap_is_valid(
            state.slots, slot_a, pos_a, slot_b, pos_b, state, context.problem, context.host_eligibility_cache
        )
    ):
        return None

    def swap() -> float:
        return state.apply_team_swap(slot_a, pos_a, slot_b, pos_b)

    # Swapping the same pair back is its own inverse.
    return Move(apply=swap, revert=swap)


def date_swap(context: MoveContext) -> Optional[Move]:
    state = context.state
    proposal = propose_date_swap(state.slots, context.rng, context.slots_by_age_group)
    if proposal is None:
        return None
    slot_a, slot_b = proposal
    if (
        slot_a in context.placement_locked
        or slot_b in context.placement_locked
        or not date_swap_is_valid(
            state.slots,
            slot_a,
            slot_b,
            state=state,
            club_busy_intervals=context.club_busy_intervals,
            split_date=context.split_date,
            allow_cross_half_moves=context.allow_cross_half_moves,
            problem=context.problem,
        )
    ):
        return None

    def swap() -> float:
        return state.apply_date_swap(slot_a, slot_b)

    # Swapping the same pair of dates back is its own inverse.
    return Move(apply=swap, revert=swap)


def within_half_date(context: MoveContext) -> Optional[Move]:
    state = context.state
    proposal = propose_date_move(state.slots, context.rng, context.problem, context.split_date)
    if proposal is None:
        return None
    index, new_date = proposal
    if index in context.placement_locked or not date_move_is_valid(
        state.slots,
        index,
        new_date,
        state=state,
        club_busy_intervals=context.club_busy_intervals,
        problem=context.problem,
    ):
        return None
    old_date = state.slots[index].date
    return Move(
        apply=lambda: state.move_date(index, new_date),
        revert=lambda: state.move_date(index, old_date),
    )


def host(context: MoveContext) -> Optional[Move]:
    state = context.state
    proposal = propose_host_move(state.slots, context.rng)
    if proposal is None:
        return None
    index, new_host = proposal
    if index in context.placement_locked or not host_move_is_valid(
        state.slots,
        index,
        new_host,
        context.club_arenas,
        context.club_calendar_status,
        state,
        context.club_busy_intervals,
        context.problem,
        context.host_eligibility_cache,
    ):
        return None
    old_host, old_arena = state.slots[index].host_club, state.slots[index].arena
    new_arena = context.club_arenas.get(new_host, old_arena)
    return Move(
        apply=lambda: state.move_host(index, new_host, new_arena),
        revert=lambda: state.move_host(index, old_host, old_arena),
    )


def slot_time(context: MoveContext) -> Optional[Move]:
    state = context.state
    proposal = propose_start_time_move(state.slots, context.rng)
    if proposal is None:
        return None
    index, new_time = proposal
    if index in context.placement_locked or not start_time_move_is_valid(
        state.slots, index, new_time, state, context.club_busy_intervals
    ):
        return None
    old_time = state.slots[index].start_time
    return Move(
        apply=lambda: state.move_slot_time(index, new_time),
        revert=lambda: state.move_slot_time(index, old_time),
    )
