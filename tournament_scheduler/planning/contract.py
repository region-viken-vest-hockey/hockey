"""Harness-neutral Stage 3 planning contracts.

Defines two stable, machine-readable JSON shapes so multiple planners
(the existing :class:`~tournament_scheduler.planning.season_planner.SeasonPlanner`,
a future generic optimizer, or an LLM/harness-driven planner) can be
verified and scored the same way, independent of any single planner's
internals:

``planning_problem`` (see :func:`build_planning_problem`)
    A normalized snapshot of everything Stage 3 needs as input: roster,
    club/arena mapping, tournament sizing config, manual operator
    adjustments, date preferences, and per-club calendar availability.
    Produced from the same Stage 1 config + Stage 2 checkpoint that
    :mod:`tournament_scheduler.pipeline.stage3_planning` already reads.

``candidate`` (see :func:`candidate_from_plan_dict` / :func:`extract_candidate`)
    A proposed season plan: a list of tournaments with their teams and
    games. This is the same shape Stage 3 already writes to the pipeline
    checkpoint under the ``"plan"`` key (see ``SeasonPlanCodec.to_dict`` in
    ``serialization/season_plan.py``) plus a small schema/source envelope,
    so existing checkpoints can be verified/scored without conversion.

``verify_candidate`` and ``score_candidate`` are pure functions over these
two dicts: no LLM calls, no dependency on ``SeasonPlanner`` internals, so
they can judge candidates produced by any planner implementation.

This module is the stable public surface and holds no logic. The parts are in
their own modules in this package: ``problem_builder`` (the problem),
``candidate_identity`` (what a candidate and a team are), ``calendar_windows``
and ``calendar_interpretations`` (when a club is busy), ``candidate_verification``
with the ``candidate_*_checks`` it runs in order, and ``candidate_scoring``
with ``opponent_scoring``.
"""

from __future__ import annotations

from tournament_scheduler.planning.calendar_interpretations import apply_calendar_interpretations
from tournament_scheduler.planning.calendar_windows import (
    club_controlled_allocation_conflict,
    external_busy_windows,
    external_calendar_conflict,
    fixed_busy_windows,
    movable_busy_windows,
    movable_calendar_opportunity,
    _time_to_minutes as _time_to_minutes,
)
from tournament_scheduler.planning.candidate_identity import (
    CANDIDATE_SCHEMA_VERSION,
    TeamIdentity,
    candidate_content_fingerprint,
    candidate_from_plan_dict,
    extract_candidate,
    # Internal helpers that repair and optimizer code imports from here.
    _parse_date as _parse_date,
    _team_identity as _team_identity,
)
from tournament_scheduler.planning.candidate_participation_checks import (
    _participation_search_evidence as _participation_search_evidence,
)
from tournament_scheduler.planning.candidate_roster_checks import HARD_MAX_CLUB_TEAMS_PER_TOURNAMENT
from tournament_scheduler.planning.candidate_scoring import score_candidate
from tournament_scheduler.planning.candidate_verification import verify_candidate
from tournament_scheduler.planning.problem_builder import PLANNING_PROBLEM_SCHEMA_VERSION, build_planning_problem

__all__ = [
    "CANDIDATE_SCHEMA_VERSION",
    "HARD_MAX_CLUB_TEAMS_PER_TOURNAMENT",
    "PLANNING_PROBLEM_SCHEMA_VERSION",
    "TeamIdentity",
    "apply_calendar_interpretations",
    "build_planning_problem",
    "candidate_content_fingerprint",
    "candidate_from_plan_dict",
    "club_controlled_allocation_conflict",
    "external_busy_windows",
    "external_calendar_conflict",
    "extract_candidate",
    "fixed_busy_windows",
    "movable_busy_windows",
    "movable_calendar_opportunity",
    "score_candidate",
    "verify_candidate",
]
