"""Single-objective local search over an existing candidate's tournament slots."""

from __future__ import annotations

import random
import time
from typing import Any, Dict, Iterable, List, Optional

from tournament_scheduler.planning.contract import CANDIDATE_SCHEMA_VERSION
from tournament_scheduler.stage3 import search_moves
from tournament_scheduler.stage3.annealing import Propose, anneal
from tournament_scheduler.stage3.search_objective import DEFAULT_WEIGHTS, resolve_weights
from tournament_scheduler.stage3.search_slots import SearchSlot, build_slots, rebuild_tournament
from tournament_scheduler.stage3.search_state import SearchState


def _initial_state(
    slots: List[SearchSlot],
    problem: Optional[Dict[str, Any]],
    weights: Optional[Dict[str, float]],
    per_age_group_weights: Optional[Dict[str, Dict[str, float]]],
) -> SearchState:
    """Score the input candidate, including any canonical baseline.

    A promoted canonical baseline rides in the problem contract. Its weighted
    change cost is folded into the objective so the search prefers the
    smallest change that resolves the problem.
    """
    facts = problem or {}
    resolved_weights = {**DEFAULT_WEIGHTS, **(weights or {})}
    change_weights = facts.get("canonical_change_weights")
    change_scale = facts.get("canonical_change_cost_scale")
    return SearchState(
        slots,
        {
            age_group: resolve_weights(resolved_weights, per_age_group_weights, age_group)
            for age_group in {slot.age_group for slot in slots}
        },
        baseline=facts.get("canonical_baseline"),
        change_weights=change_weights if isinstance(change_weights, dict) else None,
        change_scale=float(change_scale) if change_scale is not None else None,
    )


def optimize_candidate(
    candidate: Dict[str, Any],
    problem: Optional[Dict[str, Any]] = None,
    *,
    iterations: int = 4000,
    seed: int = 0,
    weights: Optional[Dict[str, float]] = None,
    per_age_group_weights: Optional[Dict[str, Dict[str, float]]] = None,
    move_dates: bool = False,
    date_swap_probability: float = 0.3,
    move_dates_within_half: bool = False,
    move_hosts: bool = False,
    move_slots: bool = False,
    plateau_iterations: Optional[int] = None,
    frozen_tournament_ids: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """Locally optimize *candidate* by reassigning teams to its existing tournament slots.

    Simulated annealing over one-for-one team swaps between same-age-group
    tournaments, minimizing a weighted combination of repeated opponent
    pairings, same-club pairings/clustering, and short turnarounds (mirrors
    the metrics in :func:`tournament_scheduler.planning.contract.score_candidate`).
    Every team's total participation count and every tournament's roster
    size are preserved exactly, by construction, since the search only ever
    swaps one team for another.

    *weights* overrides :data:`DEFAULT_WEIGHTS` globally; *per_age_group_weights*
    (``{age_group: {name: value}}``) additionally overrides specific weights
    for a single age group on top of that, since different age groups can
    need different tradeoffs between opponent diversity and turnaround
    spacing.

    When *move_dates* is true, the search also considers swapping two
    same-age-group tournaments' dates (each tournament keeps its own arena,
    host and teams — see :func:`propose_date_swap`), attempted with
    probability *date_swap_probability* each step and a team swap otherwise.
    Off by default, matching the first optimizer version's "skeleton taken
    as given" behavior.

    When *move_dates_within_half* is true, the search also
    considers moving a single tournament to a genuinely new date drawn from
    the planning window (not just swapping between two already-scheduled
    dates), restricted to the same side of ``problem["christmas_split_date"]``
    as its current date -- see :func:`propose_date_move`.
    Like *move_dates*, moving a tournament across the Christmas boundary is
    rejected unless ``problem["allow_cross_half_moves"]`` is set.

    When *move_hosts* is true, the search also considers
    reassigning a tournament's host club to another club already fielding a
    team in that same tournament (a deterministic fact, not a heuristic
    ranking — see :func:`propose_host_move`), rejecting any club whose
    calendar status (``problem["club_calendar_status"]``) is not
    ``"known"`` and any move that would double-book the new host's arena.

    When *move_slots* is true, the search also considers
    reassigning a tournament's start time among a fixed set of candidate
    windows (see :data:`SLOT_TIME_CANDIDATES`), rejecting any move that
    would double-book its arena. The planning_problem contract does not
    carry per-time external calendar evidence, so this move only checks
    for conflicts against sibling tournaments in the same candidate, not a
    host's real external bookings.

    *move_dates*/*move_hosts*/*move_slots* each add to the same per-step
    "try a special move instead of a team swap" probability
    (*date_swap_probability*); when more than one is enabled, the move kind
    attempted each such step is chosen uniformly at random among them.

    *frozen_tournament_ids* restricts the search to a bounded neighborhood:
    every listed tournament is added to both the placement and participant
    locks, so no move kind can touch it. The local repair providers use this to
    run the same search over one affected age group while proving that every
    tournament outside it stays byte-for-byte unchanged.

    The search stops early once it plateaus -- no improvement to the
    best-ever score for *plateau_iterations* consecutive proposals (default
    ``max(500, 50 * number of slots)``) -- rather than always consuming the
    full *iterations* budget on an already-converged season.
    ``result["source"]["search_summary"]`` records why the search stopped
    and how many moves were attempted/valid/accepted/improving;
    ``result["source"]["timings"]`` records wall-clock phase durations.

    Per-step objective/feasibility evaluation is incremental (see
    :class:`SearchState`): a proposed move's score delta and validity are
    computed from indexes covering only the entities that move touches, not
    by rescanning/rebuilding the whole season, so cost scales with the
    season size only once (index construction), not on every step.

    Deterministic for a given *seed*. Returns a new candidate dict; does not
    mutate *candidate*.
    """
    timings: Dict[str, float] = {}
    t_start = time.perf_counter()

    slots, untouched = build_slots(candidate, problem)
    timings["baseline_construction"] = time.perf_counter() - t_start
    if not slots or iterations <= 0:
        return dict(candidate)

    special_moves: List[Propose] = [
        move
        for enabled, move in (
            (move_dates, search_moves.date_swap),
            (move_dates_within_half, search_moves.within_half_date),
            (move_hosts, search_moves.host),
            (move_slots, search_moves.slot_time),
        )
        if enabled
    ]

    t0 = time.perf_counter()
    frozen_ids = {str(item) for item in frozen_tournament_ids or ()}
    state = _initial_state(slots, problem, weights, per_age_group_weights)
    context = search_moves.build_move_context(state, random.Random(seed), problem, frozen_ids)
    timings["index_construction"] = time.perf_counter() - t0

    initial_score = state.total
    t0 = time.perf_counter()
    search = anneal(
        context,
        iterations=iterations,
        special_moves=special_moves,
        special_move_probability=date_swap_probability,
        plateau_limit=plateau_iterations if plateau_iterations is not None else max(500, 50 * len(slots)),
    )
    timings["search"] = time.perf_counter() - t0

    t0 = time.perf_counter()
    rebuilt_tournaments = [
        rebuild_tournament(slot)
        if (slot.changed or slot.date_changed or slot.host_changed or slot.start_time_changed)
        else slot.tournament
        for slot in slots
    ]
    timings["candidate_rebuild"] = time.perf_counter() - t0
    timings["total"] = time.perf_counter() - t_start

    result = dict(candidate)
    result["schema_version"] = candidate.get("schema_version", CANDIDATE_SCHEMA_VERSION)
    result["tournaments"] = rebuilt_tournaments + untouched
    result["source"] = {
        "planner": "stage3_optimizer",
        "version": None,
        "base_source": candidate.get("source"),
        "iterations": iterations,
        "seed": seed,
        "objective_before": initial_score,
        "objective_after": search.best_score,
        "frozen_tournament_count": len(frozen_ids),
        "per_age_group_weights": per_age_group_weights or None,
        "move_dates": move_dates,
        "move_hosts": move_hosts,
        "move_slots": move_slots,
        "canonical_baseline": (
            {
                "change_cost": state.change_total,
                "change_cost_objective": state.change_scale * state.change_total,
                "change_scale": state.change_scale,
                "placed_locked_slots": len(context.placement_locked),
                "participants_locked_slots": len(context.participants_locked),
            }
            if state.has_baseline
            else None
        ),
        "timings": timings,
        "search_summary": {
            "iterations_budget": iterations,
            "iterations_consumed": search.iterations_consumed,
            "stop_reason": search.stop_reason,
            "attempted_moves": search.attempted,
            "valid_moves": search.valid,
            "accepted_moves": search.accepted,
            "improved_moves": search.improved,
            "plateau_iterations": search.plateau_limit,
        },
    }
    return result
