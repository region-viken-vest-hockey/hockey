"""Per-tournament roster rules of the Stage 3 CP-SAT participant model.

The solver must judge a roster by the same facts as the independent verifier:

* a withdrawal shrinks the pool for the tournaments it covers, and a withdrawn
  team is never assigned to one of them;
* an active guest reservation occupies a place, but a guest is never a candidate
  for another tournament;
* a team that an accepted change put in, or took out of, a tournament stays so;
* a pinned tournament (locked, operator-pinned, outside the scope or already
  played) is a fact. Its roster is copied and is not judged again, so one old
  irregular roster cannot make a whole age group unsolvable.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

from tournament_scheduler.participation.tournament_shape import field_with_guest_places, tournament_shape
from tournament_scheduler.participation.withdrawals import (
    withdrawn_team_identities_for_tournament,
)
from tournament_scheduler.shape.effective_shape import shape_violation
from tournament_scheduler.stage3.cpsat_scope import fix_accepted_memberships, fix_immovable_teams


def shape_refusal(
    slot: Any, registered_count: int, problem: Optional[Mapping[str, Any]]
) -> Optional[Dict[str, Any]]:
    """Why *slot*'s fixed size is not a legal shape, or ``None`` when it is.

    An input-constrained shape (the whole pool is too small) is legal; only one
    that the pool could avoid is refused.
    """
    if slot.pinned:
        return None
    shape = tournament_shape(
        problem,
        slot.tournament_id,
        slot.age_group,
        slot.on_date.isoformat(),
        registered_count=registered_count,
        configured_rounds=((problem or {}).get("rounds_per_tournament") or {}).get(slot.age_group),
        parallel_game_capacity=((problem or {}).get("parallel_games") or {}).get(slot.age_group),
        field_with_guests=field_with_guest_places(slot.roster_size, slot.guest_places, len(slot.guests)),
    )
    places = slot.roster_size + slot.guest_places
    if not shape_violation(shape, places, 0):
        return None
    return {
        "reason": "bye_team_not_allowed",
        "tournament_id": slot.tournament_id,
        "age_group": slot.age_group,
        "roster_size": places,
        "required_team_count": shape.effective_team_count,
    }


def add_roster_constraints(
    model: Any,
    x: Mapping[Any, Any],
    slot: Any,
    eligible: Sequence[Any],
    problem: Optional[Mapping[str, Any]],
    movable: Optional[frozenset[str]],
) -> None:
    """Fix or bound which *eligible* teams may fill *slot*.

    When the available pool is exactly as large as the roster, the fixed size
    already forces every available team in: no separate full-pool rule is needed.
    """
    model.Add(sum(x[(slot.index, identity)] for identity in eligible) == slot.roster_size)
    if slot.pinned:
        baseline = set(slot.baseline_team_ids)
        for identity in eligible:
            model.Add(x[(slot.index, identity)] == int(identity in baseline))
        return
    withdrawn = withdrawn_team_identities_for_tournament(
        problem, slot.tournament_id, slot.age_group, slot.on_date.isoformat()
    )
    for identity in eligible:
        if identity in withdrawn:
            model.Add(x[(slot.index, identity)] == 0)
    fix_accepted_memberships(model, x, slot, eligible, problem)
    if movable is not None:
        fix_immovable_teams(model, x, slot, [i for i in eligible if i not in withdrawn], movable)


def add_one_tournament_per_date(
    model: Any,
    x: Mapping[Any, Any],
    slot_by_index: Mapping[int, Any],
    slots_by_age_date: Mapping[Any, List[int]],
    identities: Iterable[Any],
) -> None:
    """No team is assigned twice on one date.

    A date that pinned tournaments already use up is closed to the team. Two
    pinned tournaments that clash are recorded history, not a choice.
    """
    for identity in identities:
        for (age_group, _on_date), indexes in slots_by_age_date.items():
            if age_group != identity[2] or len(indexes) < 2:
                continue
            slots = [slot_by_index[index] for index in indexes if (index, identity) in x]
            choices = [x[(slot.index, identity)] for slot in slots if not slot.pinned]
            taken = any(slot.pinned and identity in slot.baseline_team_ids for slot in slots)
            if choices and (taken or len(choices) > 1):
                model.Add(sum(choices) <= int(not taken))
