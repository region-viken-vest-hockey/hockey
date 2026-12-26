"""Seeded date-swap search that removes hard conflicts within gap bounds.

Conflicts such as two tournaments overlapping in one arena come from when and
where tournaments happen, and often span two age groups, so this pass searches
the whole season at once. It only swaps dates: arena, host and roster stay
put, which keeps opponent diversity, clustering and participation unchanged.
"""

from __future__ import annotations

import math
import random
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

from tournament_scheduler.planning.contract import _parse_date
from tournament_scheduler.stage3.date_moves import apply_date_swap, date_swap_is_valid
from tournament_scheduler.stage3.search_slots import SearchSlot, TeamIdentity, rebuild_tournament


def per_age_group_gaps(
    slots: List[SearchSlot],
) -> Dict[str, Tuple[int, int, Optional[int]]]:
    """Cheap, slot-state-only per-age-group turnaround metrics: (gaps under
    7 days, gaps under 14 days, min turnaround days).

    A season-wide total can hide one age group regressing while others
    improve, so the repair search bounds these per age group, not just in
    aggregate.
    Computed directly from slot dates (no candidate materialization/
    ``score_candidate`` call needed), so it's cheap enough to call on every
    search step.
    """
    dates_by_team: Dict[TeamIdentity, List[date]] = {}
    for slot in slots:
        for identity in slot.team_ids:
            dates_by_team.setdefault(identity, []).append(slot.date)
    gaps_7_by_group: Dict[str, int] = {}
    gaps_14_by_group: Dict[str, int] = {}
    min_turnaround_by_group: Dict[str, int] = {}
    for identity, dates in dates_by_team.items():
        age_group = identity[2]
        ordered = sorted(dates)
        for prev, nxt in zip(ordered, ordered[1:]):
            gap = (nxt - prev).days
            if gap < 7:
                gaps_7_by_group[age_group] = gaps_7_by_group.get(age_group, 0) + 1
            if gap < 14:
                gaps_14_by_group[age_group] = gaps_14_by_group.get(age_group, 0) + 1
            if age_group not in min_turnaround_by_group or gap < min_turnaround_by_group[age_group]:
                min_turnaround_by_group[age_group] = gap
    age_groups = {identity[2] for identity in dates_by_team}
    return {
        age_group: (
            gaps_7_by_group.get(age_group, 0),
            gaps_14_by_group.get(age_group, 0),
            min_turnaround_by_group.get(age_group),
        )
        for age_group in age_groups
    }


def _gaps_within_bounds(
    trial: Dict[str, Tuple[int, int, Optional[int]]],
    baseline: Dict[str, Tuple[int, int, Optional[int]]],
) -> bool:
    """True if *trial* is no worse than *baseline* in every age group."""
    for age_group, (baseline_g7, baseline_g14, baseline_min) in baseline.items():
        trial_g7, trial_g14, trial_min = trial.get(age_group, (0, 0, None))
        if trial_g7 > baseline_g7 or trial_g14 > baseline_g14:
            return False
        if baseline_min is not None:
            if trial_min is None or trial_min < baseline_min:
                return False
    return True


def search_conflict_repair(
    slots: List[SearchSlot],
    untouched: List[Dict[str, Any]],
    base_candidate_template: Dict[str, Any],
    problem: Optional[Dict[str, Any]],
    baseline_violations: int,
    baseline_gaps_7: int,
    baseline_gaps_14: int,
    baseline_per_age_group_gaps: Dict[str, Tuple[int, int, Optional[int]]],
    baseline_dates: List[date],
    iterations: int,
    seed: int,
) -> Tuple[int, int, int, List[date]]:
    """One seeded bounded local-search restart over *slots*' dates.

    Mutates *slots* during the search but always restores it to
    *baseline_dates* before returning — callers own applying whichever
    result (this seed's, another seed's, or the baseline) wins. Never
    accepts a swap that would push the season's hard-violation count, the
    season-wide turnaround gap totals, or *any single age group's*
    turnaround gaps worse than the input baseline. The cheap per-age-group
    gap check runs before the expensive full-candidate verifier call, so an
    infeasible move is rejected without materializing/verifying at all.
    """
    from tournament_scheduler.planning.contract import verify_candidate

    split_date = _parse_date((problem or {}).get("christmas_split_date"))
    allow_cross_half_moves = bool((problem or {}).get("allow_cross_half_moves"))

    def _materialize() -> Dict[str, Any]:
        result = dict(base_candidate_template)
        result["tournaments"] = [
            rebuild_tournament(slot) if (slot.changed or slot.date_changed) else slot.tournament
            for slot in slots
        ] + untouched
        return result

    def _violation_count() -> int:
        return len(verify_candidate(_materialize(), problem)["violations"])

    def _score(violations: int, gaps_7: int, gaps_14: int) -> float:
        return violations * 1_000_000.0 + gaps_7 * 1_000.0 + gaps_14

    rng = random.Random(seed)
    current_v, current_g7, current_g14 = baseline_violations, baseline_gaps_7, baseline_gaps_14
    current_score = _score(current_v, current_g7, current_g14)
    best_v, best_g7, best_g14 = current_v, current_g7, current_g14
    best_score = current_score
    best_dates = list(baseline_dates)

    for step in range(iterations):
        if best_v == 0:
            break
        i, j = rng.sample(range(len(slots)), 2)
        if slots[i].date == slots[j].date:
            continue
        if not date_swap_is_valid(
            slots, i, j, split_date=split_date, allow_cross_half_moves=allow_cross_half_moves
        ):
            continue

        apply_date_swap(slots, i, j)

        trial_per_age_group_gaps = per_age_group_gaps(slots)
        if not _gaps_within_bounds(trial_per_age_group_gaps, baseline_per_age_group_gaps):
            apply_date_swap(slots, i, j)  # revert: self-inverse
            continue

        trial_g7 = sum(g7 for g7, _, _ in trial_per_age_group_gaps.values())
        trial_g14 = sum(g14 for _, g14, _ in trial_per_age_group_gaps.values())
        if trial_g7 > baseline_gaps_7 or trial_g14 > baseline_gaps_14:
            apply_date_swap(slots, i, j)
            continue

        trial_v = _violation_count()
        if trial_v > baseline_violations:
            apply_date_swap(slots, i, j)
            continue

        trial_score = _score(trial_v, trial_g7, trial_g14)
        delta = trial_score - current_score
        temperature = max(1e-6, 1.0 - step / iterations)
        accept = delta <= 0 or rng.random() < math.exp(-delta / (temperature * 1000.0))
        if accept:
            current_v, current_g7, current_g14 = trial_v, trial_g7, trial_g14
            current_score = trial_score
            if trial_score < best_score:
                best_score = trial_score
                best_v, best_g7, best_g14 = trial_v, trial_g7, trial_g14
                best_dates = [slot.date for slot in slots]
        else:
            apply_date_swap(slots, i, j)

    for slot, d in zip(slots, baseline_dates):
        slot.date = d
        slot.date_changed = False

    return best_v, best_g7, best_g14, best_dates
