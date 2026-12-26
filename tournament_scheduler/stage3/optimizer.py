"""Stable entry point for the generic Stage 3 candidate optimizer.

A harness-neutral, non-hockey-specific local search over an existing
candidate plan. It does not depend on ``SeasonPlanner`` internals and makes no
LLM calls; ``verify_candidate`` and ``score_candidate`` remain the sole
authority on whether its output is acceptable.

- The tournament *skeleton* (arenas, hosts and how many teams each tournament
  holds) is taken from the input candidate. The search never invents
  tournament slots.
- Within each age group teams are swapped one for one between tournaments, so
  every team's participation count and every roster size stay as in the input.
- Dates, hosts and start times only move when the caller asks for it.
- Games for changed tournaments are regenerated with the shared round-robin
  generator.

The search only runs when asked for explicitly (``rvv-miniputt plan
optimize``, interactive Stage 3 or a repair provider). Callers import from
here; each part lives in one focused module:

``search_slots``, ``search_counts``
    the mutable per-tournament view and the counts taken from it
``search_objective``, ``search_counters``, ``search_state``
    the weighted objective, its incremental counters and the live state
``team_swap_moves``, ``date_moves``, ``placement_moves``
    one neighborhood each: draw a candidate and check hard rules
``search_moves``, ``annealing``, ``local_search``
    proposals, the seeded acceptance loop and ``optimize_candidate``
``pareto_search``
    several weight vectors with one archive of undominated candidates
``participant_metrics``, ``participant_search``
    participant-only optimization that may not worsen any protected metric
``conflict_repair_search``, ``conflict_repair``
    date swaps that remove hard conflicts
"""

from __future__ import annotations

from tournament_scheduler.stage3.conflict_repair import (
    repair_schedule_conflicts_bounded,
    repair_schedule_conflicts_bounded_multi_seed,
)
from tournament_scheduler.stage3.local_search import optimize_candidate
from tournament_scheduler.stage3.pareto_search import optimize_candidate_pareto
from tournament_scheduler.stage3.participant_search import (
    optimize_candidate_participants_bounded,
    optimize_candidate_participants_bounded_multi_seed,
)
from tournament_scheduler.stage3.search_objective import DEFAULT_WEIGHTS

__all__ = [
    "DEFAULT_WEIGHTS",
    "optimize_candidate",
    "optimize_candidate_pareto",
    "optimize_candidate_participants_bounded",
    "optimize_candidate_participants_bounded_multi_seed",
    "repair_schedule_conflicts_bounded",
    "repair_schedule_conflicts_bounded_multi_seed",
]
