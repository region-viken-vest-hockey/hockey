"""Multi-objective search over a deliberate sequence of weight vectors.

One call drives the single-objective local search once per weight vector and
keeps a bounded archive of candidates that no other candidate dominates, so a
caller gets a small portfolio of different tradeoffs without choosing weights
first. Dominance is checked once per epoch on the full score, never inside
the search loop.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from tournament_scheduler.planning.contract import CANDIDATE_SCHEMA_VERSION
from tournament_scheduler.scoring.pareto import dominates, vectors_equal
from tournament_scheduler.stage3.local_search import optimize_candidate
from tournament_scheduler.stage3.pareto_archive import (
    default_pareto_weight_vectors,
    downselect_archive,
    objective_vector,
)
from tournament_scheduler.stage3.search_objective import DEFAULT_WEIGHTS


def optimize_candidate_pareto(
    candidate: Dict[str, Any],
    problem: Optional[Dict[str, Any]] = None,
    *,
    iterations_per_epoch: int = 2000,
    seed: int = 0,
    weight_vectors: Optional[List[Dict[str, float]]] = None,
    per_age_group_weights: Optional[Dict[str, Dict[str, float]]] = None,
    move_dates: bool = False,
    date_swap_probability: float = 0.3,
    move_dates_within_half: bool = False,
    move_hosts: bool = False,
    move_slots: bool = False,
    max_archive_size: int = 5,
) -> Dict[str, Any]:
    """Multi-objective Stage 3 search over a small, deliberate sequence of
    weight-vector epochs, maintaining one bounded non-dominated archive
    across all of them.

    Each epoch calls :func:`optimize_candidate` unchanged (same fast,
    incrementally-scored inner loop) with *weights* set to that epoch's
    entry from *weight_vectors* (default: :func:`default_pareto_weight_vectors`,
    one corner per :data:`DEFAULT_WEIGHTS` key plus a balanced epoch).
    After each epoch, the resulting candidate is scored once with
    :func:`tournament_scheduler.planning.contract.score_candidate` and
    checked against the running archive: dominated/duplicate results are
    dropped, and any archive entries the new result dominates are removed.

    Returns a dict with:

    - ``baseline_objective_vector`` / ``baseline_score``: the input
      candidate's own objective vector, for comparison.
    - ``candidates``: up to *max_archive_size* non-dominated entries, each
      with ``candidate``, ``objective_vector``, ``score`` (the full
      :func:`score_candidate` breakdown), ``weights_used``, ``epoch``,
      ``dominates_baseline``, and an independent ``verify_result`` --
      :func:`~tournament_scheduler.planning.contract.verify_candidate` runs
      on each epoch's result *before* it is compared with the archive, so
      only verified candidates can dominate, deduplicate or occupy an archive
      slot. Each epoch summary records its own ``verify_result`` and
      ``admitted_to_archive`` flag.
    - ``search_summary``: epoch count and, per epoch, the weights used and
      the underlying :func:`optimize_candidate` call's own search summary.

    Deterministic for a given *seed* (each epoch uses ``seed + epoch_index``).
    Does not mutate *candidate*.
    """
    from tournament_scheduler.planning.contract import score_candidate, verify_candidate

    resolved_weights = dict(DEFAULT_WEIGHTS)
    resolved_vectors = weight_vectors or default_pareto_weight_vectors(resolved_weights)

    baseline_score = score_candidate(candidate, problem=problem)
    baseline_vector = objective_vector(baseline_score)

    archive: List[Dict[str, Any]] = []

    def _try_add(entry: Dict[str, Any]) -> None:
        nonlocal archive
        for existing in archive:
            if vectors_equal(existing["vector"], entry["vector"]) or dominates(existing["vector"], entry["vector"]):
                return
        archive = [existing for existing in archive if not dominates(entry["vector"], existing["vector"])]
        archive.append(entry)

    epoch_summaries: List[Dict[str, Any]] = []
    for epoch, weights in enumerate(resolved_vectors):
        epoch_seed = seed + epoch
        epoch_result = optimize_candidate(
            candidate,
            problem,
            iterations=iterations_per_epoch,
            seed=epoch_seed,
            weights=weights,
            per_age_group_weights=per_age_group_weights,
            move_dates=move_dates,
            date_swap_probability=date_swap_probability,
            move_dates_within_half=move_dates_within_half,
            move_hosts=move_hosts,
            move_slots=move_slots,
        )
        epoch_score = score_candidate(epoch_result, problem=problem)
        epoch_vector = objective_vector(epoch_score)
        # Verify before comparing: an illegal proposal with attractive soft
        # metrics must not dominate, deduplicate or consume a bounded-front
        # slot that a legal candidate could have held. The verdict is
        # kept in the epoch summary so rejected epochs stay auditable.
        epoch_verify = verify_candidate(epoch_result, problem)
        admitted = bool(epoch_verify.get("ok"))
        epoch_summaries.append(
            {
                "epoch": epoch,
                "weights": weights,
                "seed": epoch_seed,
                "objective_vector": epoch_vector,
                "search_summary": (epoch_result.get("source") or {}).get("search_summary"),
                "verify_result": epoch_verify,
                "admitted_to_archive": admitted,
            }
        )
        if not admitted:
            continue
        _try_add(
            {
                "candidate": epoch_result,
                "vector": epoch_vector,
                "score": epoch_score,
                "weights": weights,
                "epoch": epoch,
                "verify_result": epoch_verify,
            }
        )

    archive = downselect_archive(archive, max_archive_size)

    candidates_out: List[Dict[str, Any]] = []
    for entry in archive:
        candidates_out.append(
            {
                "candidate": entry["candidate"],
                "objective_vector": entry["vector"],
                "score": entry["score"],
                "weights_used": entry["weights"],
                "epoch": entry["epoch"],
                "verify_result": entry["verify_result"],
                "dominates_baseline": (
                    dominates(entry["vector"], baseline_vector) or vectors_equal(entry["vector"], baseline_vector)
                ),
            }
        )

    return {
        "schema_version": CANDIDATE_SCHEMA_VERSION,
        "baseline_objective_vector": baseline_vector,
        "baseline_score": baseline_score,
        "candidates": candidates_out,
        "search_summary": {
            "epochs": len(resolved_vectors),
            "epoch_summaries": epoch_summaries,
            "archive_size": len(candidates_out),
        },
    }
