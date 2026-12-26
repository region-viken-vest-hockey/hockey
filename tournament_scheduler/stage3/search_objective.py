"""Weighted objective, baseline change cost and locks for the local search."""

from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Optional, Set, Tuple

from tournament_scheduler.season.baseline_overlay import DEFAULT_CHANGE_COST_SCALE, DEFAULT_CHANGE_WEIGHTS
from tournament_scheduler.stage3.search_counts import (
    club_supply_by_age,
    count_club_pairs,
    count_squad_pairs,
    exposure_excess,
    subject_club_exposure,
)
from tournament_scheduler.stage3.search_slots import SearchSlot, TeamIdentity, normalize_optional

DEFAULT_WEIGHTS: Dict[str, float] = {
    "pair_repeat": 3.0,
    # Aggregate club-pair co-occurrence is a separate, lower-priority diversity
    # objective: it keeps overall inter-club mixing even where per-subject
    # expectation cannot flag a forced repetition (e.g. a two-club age group).
    "club_pair_repeat": 1.0,
    "same_club_pairing": 1.0,
    "same_club_cluster": 2.0,
    # A dedicated, steep penalty for the 3rd-or-later team from
    # one club in a tournament, on top of `same_club_cluster`'s quadratic
    # term -- keeps a plain 2-team club pairing cheap while making a 2 -> 3
    # swap a significant regression the search only accepts when nothing
    # cheaper is available.
    "same_club_excess_over_2": 30.0,
    "gap_under_7": 5.0,
    "gap_under_14": 1.0,
}


def resolve_weights(
    base_weights: Dict[str, float],
    per_age_group: Optional[Dict[str, Dict[str, float]]],
    age_group: str,
) -> Dict[str, float]:
    resolved = dict(base_weights)
    if per_age_group and age_group in per_age_group:
        resolved.update(per_age_group[age_group])
    return resolved


def resolve_change_weights(overrides: Optional[Dict[str, float]]) -> Dict[str, float]:
    resolved = dict(DEFAULT_CHANGE_WEIGHTS)
    for key, value in (overrides or {}).items():
        if key in resolved:
            try:
                resolved[key] = float(value)
            except (TypeError, ValueError):
                continue
    return resolved


def baseline_snapshots(baseline: Optional[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    if not baseline:
        return {}
    return {
        str(snapshot.get("id")): snapshot
        for snapshot in baseline.get("tournaments", []) or []
        if snapshot.get("id")
    }


def slot_change_category(slot: SearchSlot, snapshot: Optional[Dict[str, Any]]) -> str:
    """Classify one slot against its canonical baseline snapshot.

    Mirrors :func:`season.baseline_overlay.change_cost` exactly (placement beats
    participant change), so an optimizer that folds this term into its
    objective is minimizing the same cost the operator sees from
    ``season diff``.
    """
    if snapshot is None:
        return "replacement"
    if (
        slot.date.isoformat() != snapshot.get("date")
        or normalize_optional(slot.arena) != normalize_optional(snapshot.get("arena"))
        or normalize_optional(slot.host_club) != normalize_optional(snapshot.get("host_club"))
        or normalize_optional(slot.start_time) != normalize_optional(snapshot.get("start_time"))
    ):
        return "placement"
    if {tuple(identity) for identity in slot.team_ids} != {
        tuple(entry) for entry in snapshot.get("participants", []) or []
    }:
        return "participants"
    return "none"


def _slot_change_cost(
    slots: List[SearchSlot],
    snapshots: Dict[str, Dict[str, Any]],
    change_weights: Dict[str, float],
) -> float:
    return sum(
        change_weights[slot_change_category(slot, snapshots.get(str(slot.tournament.get("id"))))]
        for slot in slots
    )


def locked_slot_indices(
    slots: List[SearchSlot], problem: Optional[Dict[str, Any]]
) -> Tuple[Set[int], Set[int]]:
    """Slot indices whose placement / participants are frozen by a canonical lock.

    The final candidate is always checked against these by
    ``planning.contract.verify_candidate``; excluding the slots from the move
    generators too means the search never wastes its budget proposing a move
    that a promoted baseline forbids.
    """
    locks = ((problem or {}).get("canonical_baseline") or {}).get("locks") or {}
    placement: Set[int] = set()
    participants: Set[int] = set()
    for index, slot in enumerate(slots):
        lock = locks.get(str(slot.tournament.get("id"))) or {}
        if lock.get("placement"):
            placement.add(index)
        if lock.get("participants"):
            participants.add(index)
    return placement, participants


def season_objective(
    slots: List[SearchSlot],
    base_weights: Dict[str, float],
    per_age_group: Optional[Dict[str, Dict[str, float]]] = None,
    *,
    baseline: Optional[Dict[str, Any]] = None,
    change_weights: Optional[Dict[str, float]] = None,
    change_scale: Optional[float] = None,
) -> float:
    total = 0.0

    # Pairs, clustering and gaps are only ever computed *within* a single age
    # group (teams from different age groups never share a tournament or a
    # participation target), so each metric can be weighted per age group by
    # attributing it to the age group its slot(s) belong to.
    pair_counts = count_squad_pairs(slots)
    slots_by_age_group: Dict[str, List[SearchSlot]] = {}
    for slot in slots:
        slots_by_age_group.setdefault(slot.age_group, []).append(slot)

    age_group_by_team: Dict[TeamIdentity, str] = {
        identity: slot.age_group for slot in slots for identity in slot.team_ids
    }

    # Opponent repetition is charged per *subject squad* on the opposing club
    # within the age group -- not on an aggregate club pair -- so a swap
    # between sibling squads of one club is not penalized as a new repeated
    # opponent, while concentrating one squad's own schedule on one club is.
    # The squad-supply expectation keeps a large multi-squad club from being
    # penalized merely for supplying more opponents.
    exposure = subject_club_exposure(slots)
    squads_by_club_age, total_by_age = club_supply_by_age(slots)
    tournament_counts: Dict[TeamIdentity, int] = {}
    for slot in slots:
        for identity in slot.team_ids:
            tournament_counts[identity] = tournament_counts.get(identity, 0) + 1
    for (subject, club), count in exposure.items():
        age_group = subject[2]
        weights = resolve_weights(base_weights, per_age_group, age_group)
        club_squads = len(squads_by_club_age.get((club, age_group), set()))
        excess = exposure_excess(
            count,
            tournament_counts.get(subject, 0),
            club_squads,
            total_by_age.get(age_group, 0),
        )
        if excess > 0:
            total += weights["pair_repeat"] * excess ** 2

    for (a, b), count in count_club_pairs(slots).items():
        if count <= 1:
            continue
        weights = resolve_weights(base_weights, per_age_group, a[1])
        total += weights["club_pair_repeat"] * (count - 1) ** 2

    for (a, b), count in pair_counts.items():
        age_group = age_group_by_team.get(a, "")
        weights = resolve_weights(base_weights, per_age_group, age_group)
        if a[0] == b[0]:
            total += weights["same_club_pairing"] * count

    for slot in slots:
        weights = resolve_weights(base_weights, per_age_group, slot.age_group)
        club_counts: Dict[str, int] = {}
        for identity in slot.team_ids:
            club_counts[identity[0]] = club_counts.get(identity[0], 0) + 1
        for club_count in club_counts.values():
            if club_count > 1:
                total += weights["same_club_cluster"] * (club_count - 1) ** 2
                total += weights["same_club_excess_over_2"] * max(0, club_count - 2)

    dates_by_team: Dict[TeamIdentity, List[date]] = {}
    for slot in slots:
        for identity in slot.team_ids:
            dates_by_team.setdefault(identity, []).append(slot.date)
    for identity, dates in dates_by_team.items():
        weights = resolve_weights(base_weights, per_age_group, age_group_by_team.get(identity, ""))
        dates.sort()
        for prev, nxt in zip(dates, dates[1:]):
            gap = (nxt - prev).days
            if gap < 7:
                total += weights["gap_under_7"]
            elif gap < 14:
                total += weights["gap_under_14"]

    # Baseline-aware planning: when a promoted canonical
    # baseline is present, fold the same weighted change cost the operator
    # sees from ``season diff`` into the search objective, so the local
    # search prefers the smallest change that resolves the problem instead
    # of freely churning already-published tournaments.
    if baseline is not None:
        scale = DEFAULT_CHANGE_COST_SCALE if change_scale is None else float(change_scale)
        total += scale * _slot_change_cost(
            slots, baseline_snapshots(baseline), resolve_change_weights(change_weights)
        )

    return total
