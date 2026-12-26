"""Priority-tier (lexicographic) solving for the Stage 3 CP-SAT participant model.

Split out of :mod:`tournament_scheduler.stage3.cpsat`: the model builder owns
*what* the objective tiers are, this helper owns *how* they are solved in
priority order.
"""

from __future__ import annotations

import math
from time import perf_counter
from typing import Any

from tournament_scheduler.stage3.cpsat_budget import SolveBudget, stopped_by_wall_clock, work_used

# Presolve can overrun a tier's share; every later tier still gets to run.
MINIMUM_TIER_WORK = 0.1


def solve_lexicographic(
    model: Any,
    solver: Any,
    x: "dict[Any, Any]",
    objective_tiers: "list[tuple[str, list[Any]]]",
    tier_values: "dict[str, float]",
    tier_diagnostics: "list[dict[str, Any]]",
    budget: SolveBudget,
) -> Any:
    """Solve priority *objective_tiers* within one total budget.

    Stage ``k`` minimizes tier ``k`` and then fixes its incumbent so no lower
    tier can trade a higher one away. ``OPTIMAL`` is returned only when every
    non-empty tier proved optimal; one bounded ``FEASIBLE`` tier makes the
    whole lexicographic result ``FEASIBLE``. A work-limited solve that the
    wall-clock safety stop interrupted is ``UNKNOWN``: its incumbent would depend
    on machine load. Per-tier status, allowance
    and proven lower bound are recorded in *tier_diagnostics*.
    """
    from ortools.sat.python import cp_model

    tiers = [(name, terms) for name, terms in objective_tiers if terms]
    started = perf_counter()
    remaining_work = budget.work
    status_code = cp_model.UNKNOWN
    all_optimal = True
    for position, (name, terms) in enumerate(tiers):
        remaining = budget.seconds - (perf_counter() - started)
        if remaining <= 0:
            return cp_model.FEASIBLE if position and remaining_work is None else cp_model.UNKNOWN
        tiers_left = len(tiers) - position
        if remaining_work is None:
            allowance = remaining / tiers_left
            solver.parameters.max_time_in_seconds = allowance
        else:
            allowance = max(remaining_work, MINIMUM_TIER_WORK) / tiers_left
            solver.parameters.max_deterministic_time = allowance
            solver.parameters.max_time_in_seconds = remaining
        expression = sum(terms)
        model.Minimize(expression)
        status_code = solver.Solve(model)
        status_name = solver.StatusName(status_code)
        unit = "budget_seconds" if remaining_work is None else "work_budget"
        tier = {"name": name, "status": status_name, unit: allowance}
        if remaining_work is not None:
            remaining_work -= work_used(solver)
            if status_code == cp_model.FEASIBLE and stopped_by_wall_clock(solver):
                tier_diagnostics.append({**tier, "stopped_by": "wall_clock"})
                return cp_model.UNKNOWN
        if status_code not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            tier_diagnostics.append(tier)
            return status_code
        value = float(solver.ObjectiveValue())
        tier_values[name] = value
        bound = math.ceil(float(solver.BestObjectiveBound()) - 1e-6)
        tier_diagnostics.append({**tier, "objective_value": value, "proven_bound": bound})
        all_optimal = all_optimal and status_code == cp_model.OPTIMAL
        if position == len(tiers) - 1:
            break
        model.Add(expression <= int(round(value)))
        model.ClearHints()
        for variable in x.values():
            model.AddHint(variable, solver.Value(variable))
    return cp_model.OPTIMAL if all_optimal else cp_model.FEASIBLE
