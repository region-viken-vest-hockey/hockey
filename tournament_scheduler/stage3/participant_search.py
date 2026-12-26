"""Baseline-bounded participant optimization within each age group."""

from __future__ import annotations

import math
import random
from dataclasses import asdict
from typing import Any, Dict, List, Optional, Tuple

from tournament_scheduler.planning.contract import CANDIDATE_SCHEMA_VERSION
from tournament_scheduler.stage3.participant_metrics import (
    GroupMetrics,
    group_metrics,
    lexicographic_score,
    strictly_better,
    within_bounds,
)
from tournament_scheduler.stage3.search_slots import SearchSlot, TeamIdentity, build_slots, rebuild_tournament
from tournament_scheduler.stage3.team_swap_moves import apply_team_swap, propose_team_swap, team_swap_is_valid


def _search_group_bounded(
    group_slots: List[SearchSlot],
    baseline_metrics: GroupMetrics,
    baseline_team_ids: List[List[TeamIdentity]],
    iterations: int,
    seed: int,
    problem: Optional[Dict[str, Any]] = None,
    host_eligibility_cache: Optional[Dict[Tuple[str, str], bool]] = None,
) -> Tuple[GroupMetrics, List[List[TeamIdentity]]]:
    """One seeded bounded local-search restart over *group_slots*.

    Mutates *group_slots* during the search but always restores it to
    *baseline_team_ids* before returning — callers own applying whichever
    result (this seed's, another seed's, or the baseline) wins. Never
    returns a result outside the feasible region: infeasible moves are
    rejected on the spot, not merely penalized.
    """
    rng = random.Random(seed)
    best_metrics = baseline_metrics
    best_team_ids = [list(ids) for ids in baseline_team_ids]
    current_score = lexicographic_score(baseline_metrics)
    best_score = current_score

    for step in range(iterations):
        move = propose_team_swap(group_slots, rng)
        if move is None:
            break
        slot_a, pos_a, slot_b, pos_b = move
        if not team_swap_is_valid(group_slots, slot_a, pos_a, slot_b, pos_b, None, problem, host_eligibility_cache):
            continue

        apply_team_swap(group_slots, slot_a, pos_a, slot_b, pos_b)
        new_metrics = group_metrics(group_slots)
        if not within_bounds(new_metrics, baseline_metrics):
            apply_team_swap(group_slots, slot_a, pos_a, slot_b, pos_b)  # revert: self-inverse
            continue

        new_score = lexicographic_score(new_metrics)
        delta = new_score - current_score
        temperature = max(1e-6, 1.0 - step / iterations)
        accept = delta <= 0 or rng.random() < math.exp(-delta / (temperature * 1000.0))
        if accept:
            current_score = new_score
            if new_score < best_score:
                best_score = new_score
                best_metrics = new_metrics
                best_team_ids = [list(slot.team_ids) for slot in group_slots]
        else:
            apply_team_swap(group_slots, slot_a, pos_a, slot_b, pos_b)

    for slot, ids in zip(group_slots, baseline_team_ids):
        slot.team_ids = list(ids)
    return best_metrics, best_team_ids


def optimize_candidate_participants_bounded(
    candidate: Dict[str, Any],
    problem: Optional[Dict[str, Any]] = None,
    *,
    iterations: int = 4000,
    seed: int = 0,
) -> Dict[str, Any]:
    """Single-seed baseline-bounded participant optimization.

    Convenience wrapper around :func:`optimize_candidate_participants_bounded_multi_seed`
    with one seed/restart.
    """
    return optimize_candidate_participants_bounded_multi_seed(
        candidate, problem, seeds=(seed,), iterations=iterations
    )


def optimize_candidate_participants_bounded_multi_seed(
    candidate: Dict[str, Any],
    problem: Optional[Dict[str, Any]] = None,
    *,
    seeds: Tuple[int, ...] = (0,),
    iterations: int = 4000,
) -> Dict[str, Any]:
    """Baseline-bounded participant optimization with multiple seeds/restarts.

    Runs :func:`_search_group_bounded` for every age group independently and
    for every seed in *seeds*, then keeps whichever seed's result is the
    best *lexicographic* improvement over that age group's own baseline
    (never a candidate that merely satisfies the bounds without improving —
    :func:`strictly_better` is the promotion gate). An age group with no
    improving seed is returned byte-for-byte identical to the input.

    ``result["source"]["per_age_group_status"]`` reports, per age group,
    ``"improved"`` or ``"unchanged"``, the baseline/optimized metrics, the
    winning seed (if any), and a reason for an ``"unchanged"`` fallback —
    so callers can report each age group on its own.
    """
    slots, untouched = build_slots(candidate, problem)
    if not slots or iterations <= 0 or not seeds:
        return dict(candidate)

    by_age_group: Dict[str, List[int]] = {}
    for index, slot in enumerate(slots):
        by_age_group.setdefault(slot.age_group, []).append(index)

    per_group_status: Dict[str, Dict[str, Any]] = {}
    host_eligibility_cache: Dict[Tuple[str, str], bool] = {}

    for age_group, indices in sorted(by_age_group.items()):
        group_slots = [slots[i] for i in indices]
        baseline_team_ids = [list(slot.team_ids) for slot in group_slots]
        baseline_metrics = group_metrics(group_slots)

        if len(indices) < 2:
            per_group_status[age_group] = {
                "status": "unchanged",
                "reason": "fewer than two tournaments in age group; nothing to swap",
                "baseline_metrics": asdict(baseline_metrics),
                "optimized_metrics": asdict(baseline_metrics),
                "seed_used": None,
            }
            continue

        overall_best_metrics = baseline_metrics
        overall_best_team_ids = baseline_team_ids
        overall_best_seed: Optional[int] = None

        for run_seed in seeds:
            candidate_metrics, candidate_team_ids = _search_group_bounded(
                group_slots, baseline_metrics, baseline_team_ids, iterations, run_seed, problem, host_eligibility_cache
            )
            if strictly_better(candidate_metrics, overall_best_metrics):
                overall_best_metrics = candidate_metrics
                overall_best_team_ids = candidate_team_ids
                overall_best_seed = run_seed

        if overall_best_seed is not None:
            for slot, ids in zip(group_slots, overall_best_team_ids):
                if ids != slot.team_ids:
                    slot.team_ids = list(ids)
                    slot.changed = True
            per_group_status[age_group] = {
                "status": "improved",
                "reason": None,
                "baseline_metrics": asdict(baseline_metrics),
                "optimized_metrics": asdict(overall_best_metrics),
                "seed_used": overall_best_seed,
            }
        else:
            for slot, ids in zip(group_slots, baseline_team_ids):
                slot.team_ids = list(ids)
                slot.changed = False
            per_group_status[age_group] = {
                "status": "unchanged",
                "reason": "no seed found a lexicographic improvement within the baseline non-regression bounds",
                "baseline_metrics": asdict(baseline_metrics),
                "optimized_metrics": asdict(baseline_metrics),
                "seed_used": None,
            }

    rebuilt_tournaments = [
        rebuild_tournament(slot) if slot.changed else slot.tournament for slot in slots
    ]

    result = dict(candidate)
    result["schema_version"] = candidate.get("schema_version", CANDIDATE_SCHEMA_VERSION)
    result["tournaments"] = rebuilt_tournaments + untouched
    result["source"] = {
        "planner": "stage3_optimizer_participants_bounded",
        "base_source": candidate.get("source"),
        "iterations": iterations,
        "seeds": list(seeds),
        "per_age_group_status": per_group_status,
    }
    return result
