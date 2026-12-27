"""Participant-only neighborhood repair through the bounded CP-SAT maintenance path.

For localized hard findings that re-staffing rosters can fix, the neighborhood
search asks the generic maintenance solver first (ADR 0008) instead of running
the stochastic local search. Placement (host, date, arena, start time) is never
moved here; a finding that needs placement keeps the local-search widening.

The solver's output is only a candidate: it is re-verified by the independent
verifier, must be hard-valid and strictly reduce the hard-violation count, and
is rejected if it transfers hosting responsibility, exactly like a local-search
result.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from tournament_scheduler.hosting.responsibility import (
    responsibility_regression_reason,
    unexplained_responsibility_transfers,
)
from tournament_scheduler.planning.verification import verify_canonical_candidate
from tournament_scheduler.repair.accepted_change_blockers import AcceptedChangeBlockers
from tournament_scheduler.repair.host_team_missing import RepairOption, _codes, candidate_fingerprint
from tournament_scheduler.stage3.cpsat_maintenance import solve_maintenance_problem
from tournament_scheduler.stage3.maintenance_problem import (
    DEFAULT_SEARCH_WORK_BUDGET,
    DIMENSION_PARTICIPANTS,
    build_participant_maintenance_problem,
)

CPSAT_ENGINE = "cp_sat"

# Hard findings a participant re-staffing can repair. Everything else
# (arena conflicts, holiday dates, an excluded host club) needs placement.
PARTICIPANT_FIXABLE_CODES = frozenset(
    {"host_team_missing", "club_hard_max_exceeded", "duplicate_participation_same_date"}
)


def participant_fixable(codes: Iterable[str]) -> bool:
    resolved = {str(code) for code in codes}
    return bool(resolved) and resolved <= PARTICIPANT_FIXABLE_CODES


def cpsat_neighborhood_options(
    candidate: Mapping[str, Any],
    problem: Mapping[str, Any],
    verification: Mapping[str, Any],
    *,
    age_groups: Sequence[str],
    neighborhood_ids: Sequence[str],
    fingerprint: str,
    tag: str,
    effects_for: Callable[[Mapping[str, Any], Mapping[str, Any]], Dict[str, Any]],
    search_work_budget: float = DEFAULT_SEARCH_WORK_BUDGET,
    seed: int = 0,
) -> Tuple[List[RepairOption], List[Dict[str, Any]], Dict[str, Any]]:
    """One verified participant-only option for the neighborhood, or why none."""
    if not age_groups:
        return [], [{"reason": "maintenance_search_no_age_group", "engine": CPSAT_ENGINE}], {}
    maintenance = build_participant_maintenance_problem(
        candidate,
        problem,
        age_groups=age_groups,
        tournament_ids=neighborhood_ids,
        search_work_budget=search_work_budget,
        seed=seed,
        repair_baseline_conflicts=True,
    )
    solved = solve_maintenance_problem(maintenance, dict(candidate), dict(problem))
    base = {"engine": CPSAT_ENGINE, "seed": int(seed)}
    before_total = sum(Counter(_codes(verification)).values())

    def objection(result: Mapping[str, Any], after: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
        after_codes = Counter(_codes(after))
        if not after.get("ok"):
            return {"reason": "search_candidate_not_hard_valid", "remaining_violation_codes": sorted(after_codes)}
        transfer = responsibility_regression_reason(candidate, result, problem)
        if transfer:
            transfers = unexplained_responsibility_transfers(candidate, result, problem)
            return {"reason": transfer, "responsibility_transfers": transfers}
        if sum(after_codes.values()) >= before_total:
            return {"reason": "no_hard_improvement", "hard_violations_before": before_total}
        return None

    result = solved.candidate if solved.has_candidate else None
    after = {} if result is None else verify_canonical_candidate(dict(result), dict(problem))
    refusal = (
        {"reason": f"maintenance_search_{solved.status}", "solver_status": solved.diagnostics.get("solver_status")}
        if result is None
        else objection(result, after)
    )
    if result is None or refusal is not None:
        blocked = AcceptedChangeBlockers(maintenance, dict(candidate), dict(problem)).refusal(
            solved.status, offers=lambda repaired, verified: objection(repaired, verified) is None
        )
        return [], [{**base, **(refusal or {}), **blocked}], {}
    result_fingerprint = candidate_fingerprint(result)
    # The result fingerprint makes replay fail closed when the apply-time solve
    # returns a different candidate than the previewed solve.
    option_id = (
        f"{fingerprint[:12]}:search_neighborhood:{int(seed)}:{tag}:{result_fingerprint}"
    )
    option = RepairOption(
        option_id=option_id,
        finding_id="search_neighborhood",
        action="search_neighborhood",
        tournament_id="",
        arguments={
            "engine": CPSAT_ENGINE,
            "seed": int(seed),
            "dimensions": [DIMENSION_PARTICIPANTS],
            "neighborhood_tournament_ids": list(neighborhood_ids),
            "patched_tournament_ids": [str(p["tournament_id"]) for p in solved.patches],
            "maintenance_problem_fingerprint": solved.problem_fingerprint,
        },
        hard_feasible=True,
        effects=effects_for(result, after),
        evidence={
            "verification_ok": True,
            "result_fingerprint": result_fingerprint,
            "engine": CPSAT_ENGINE,
            "seed": int(seed),
            "solver_status": solved.diagnostics.get("solver_status"),
        },
    )
    return [option], [], {option_id: result}
