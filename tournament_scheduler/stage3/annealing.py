"""Seeded simulated-annealing loop over the local search's move proposals."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable, Optional, Sequence

from tournament_scheduler.stage3.search_moves import Move, MoveContext, team_swap

Propose = Callable[[MoveContext], Optional[Move]]


@dataclass
class AnnealingResult:
    """What one run did: the best score, the counters and why it stopped."""

    best_score: float
    plateau_limit: int
    iterations_consumed: int = 0
    stop_reason: str = "max_iterations"
    attempted: int = 0
    valid: int = 0
    accepted: int = 0
    improved: int = 0


def anneal(
    context: MoveContext,
    *,
    iterations: int,
    special_moves: Sequence[Propose],
    special_move_probability: float,
    plateau_limit: int,
) -> AnnealingResult:
    """Run the search on ``context.state`` in place.

    Every step tries one of *special_moves*, chosen uniformly, with
    *special_move_probability*, and a team swap otherwise. The order of random
    draws decides the outcome for a seed, so it must stay stable.
    """
    rng = context.rng
    current_score = context.state.total
    result = AnnealingResult(best_score=current_score, plateau_limit=plateau_limit)
    since_improvement = 0
    # With a special move enabled one may still be possible even when no team
    # swap is (e.g. single-tournament age groups), so only then keep going.
    can_move = bool(special_moves) or context.team_swaps_possible

    while result.iterations_consumed < iterations:
        if since_improvement >= plateau_limit:
            result.stop_reason = "plateau"
            break
        # Every proposal counts toward the plateau, valid or not, so a run
        # stuck on infeasible moves still stops promptly instead of silently
        # using up the rest of the budget.
        since_improvement += 1
        result.attempted += 1
        if not can_move:
            result.stop_reason = "no_moves_possible"
            break

        try_special = bool(special_moves) and rng.random() < special_move_probability
        propose = rng.choice(special_moves) if try_special else team_swap
        move = propose(context)
        step = result.iterations_consumed
        result.iterations_consumed += 1
        if move is None:
            continue
        result.valid += 1

        delta = move.apply()
        temperature = max(1e-6, 1.0 - step / iterations)
        if delta <= 0 or rng.random() < math.exp(-delta / (temperature * 5)):
            result.accepted += 1
            if delta < -1e-9:
                result.improved += 1
            current_score += delta
            if current_score < result.best_score - 1e-9:
                result.best_score = current_score
                since_improvement = 0
        else:
            move.revert()
    return result
