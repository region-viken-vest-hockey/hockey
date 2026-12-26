"""Baseline-bounded date-swap repair of hard schedule conflicts."""

from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from tournament_scheduler.planning.contract import CANDIDATE_SCHEMA_VERSION
from tournament_scheduler.stage3.conflict_repair_search import per_age_group_gaps, search_conflict_repair
from tournament_scheduler.stage3.search_slots import build_slots, rebuild_tournament


def repair_schedule_conflicts_bounded(
    candidate: Dict[str, Any],
    problem: Optional[Dict[str, Any]] = None,
    *,
    iterations: int = 8000,
    seed: int = 0,
) -> Dict[str, Any]:
    """Single-seed baseline-bounded schedule-conflict repair.

    Convenience wrapper around :func:`repair_schedule_conflicts_bounded_multi_seed`
    with one seed/restart.
    """
    return repair_schedule_conflicts_bounded_multi_seed(
        candidate, problem, seeds=(seed,), iterations=iterations
    )


def repair_schedule_conflicts_bounded_multi_seed(
    candidate: Dict[str, Any],
    problem: Optional[Dict[str, Any]] = None,
    *,
    seeds: Tuple[int, ...] = (0,),
    iterations: int = 8000,
) -> Dict[str, Any]:
    """Baseline-bounded date-swap-only repair for hard schedule conflicts,
    with multiple seeds/restarts.

    Searches for a sequence of tournament-date swaps (arena/host/roster
    unchanged) that reduces the season's hard-violation count — e.g.
    `arena_interval_conflict` — without pushing turnaround gaps worse than
    the input. Runs across the whole season at once (not per age group),
    since a skeleton conflict like two different age groups sharing an
    arena at an overlapping time can only be fixed by a swap that spans
    them. Keeps whichever seed's result is the best (fewest violations,
    then fewest turnaround-gap regressions); the season is returned
    byte-for-byte unchanged if no seed improves on the baseline, including
    when the baseline already has zero hard violations (nothing to repair).
    """
    from tournament_scheduler.planning.contract import verify_candidate

    slots, untouched = build_slots(candidate, problem)
    if len(slots) < 2 or iterations <= 0 or not seeds:
        return dict(candidate)

    base_candidate_template = dict(candidate)
    base_candidate_template["schema_version"] = candidate.get("schema_version", CANDIDATE_SCHEMA_VERSION)

    def _materialize_initial() -> Dict[str, Any]:
        result = dict(base_candidate_template)
        result["tournaments"] = [slot.tournament for slot in slots] + untouched
        return result

    baseline_candidate = _materialize_initial()
    baseline_violations = len(verify_candidate(baseline_candidate, problem)["violations"])

    if baseline_violations == 0:
        result = dict(candidate)
        result["source"] = {
            "planner": "stage3_optimizer_schedule_repair",
            "base_source": candidate.get("source"),
            "status": "unchanged",
            "reason": "baseline already has zero hard violations; nothing to repair",
            "seed_used": None,
            "baseline_violations": 0,
            "best_violations": 0,
        }
        return result

    baseline_per_age_group_gaps = per_age_group_gaps(slots)
    baseline_gaps_7 = sum(g7 for g7, _, _ in baseline_per_age_group_gaps.values())
    baseline_gaps_14 = sum(g14 for _, g14, _ in baseline_per_age_group_gaps.values())
    baseline_dates = [slot.date for slot in slots]

    overall_best_violations = baseline_violations
    overall_best_gaps_7 = baseline_gaps_7
    overall_best_gaps_14 = baseline_gaps_14
    overall_best_dates = baseline_dates
    overall_best_seed: Optional[int] = None

    for run_seed in seeds:
        trial_violations, trial_gaps_7, trial_gaps_14, trial_dates = search_conflict_repair(
            slots,
            untouched,
            base_candidate_template,
            problem,
            baseline_violations,
            baseline_gaps_7,
            baseline_gaps_14,
            baseline_per_age_group_gaps,
            baseline_dates,
            iterations,
            run_seed,
        )
        improved = trial_violations < overall_best_violations or (
            trial_violations == overall_best_violations
            and (trial_gaps_7 < overall_best_gaps_7 or trial_gaps_14 < overall_best_gaps_14)
        )
        if improved:
            overall_best_violations = trial_violations
            overall_best_gaps_7 = trial_gaps_7
            overall_best_gaps_14 = trial_gaps_14
            overall_best_dates = trial_dates
            overall_best_seed = run_seed

    if overall_best_seed is not None:
        for slot, d in zip(slots, overall_best_dates):
            if d != slot.date:
                slot.date = d
                slot.date_changed = True
        status = "improved"
        reason = None
    else:
        for slot, d in zip(slots, baseline_dates):
            slot.date = d
            slot.date_changed = False
        status = "unchanged"
        reason = "no seed found a date-swap sequence that reduces hard violations without regressing turnaround gaps"

    result = dict(base_candidate_template)
    result["tournaments"] = [
        rebuild_tournament(slot) if (slot.changed or slot.date_changed) else slot.tournament
        for slot in slots
    ] + untouched
    result["source"] = {
        "planner": "stage3_optimizer_schedule_repair",
        "base_source": candidate.get("source"),
        "iterations": iterations,
        "seeds": list(seeds),
        "status": status,
        "reason": reason,
        "seed_used": overall_best_seed,
        "baseline_violations": baseline_violations,
        "best_violations": overall_best_violations,
        "baseline_gaps_under_7": baseline_gaps_7,
        "best_gaps_under_7": overall_best_gaps_7,
        "baseline_gaps_under_14": baseline_gaps_14,
        "best_gaps_under_14": overall_best_gaps_14,
    }
    return result
