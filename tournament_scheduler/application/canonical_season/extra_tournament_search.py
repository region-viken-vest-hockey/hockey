"""Read-only search for extra tournaments that give teams the tournaments they are missing.

Used when the existing tournaments together have too few places, so no roster change can help.
CP-SAT chooses host, day, start time and teams together; the canonical batch dry-run then judges
the whole proposal. A choice that the dry-run refuses is ruled out, and the search runs again.
The result is a scenario document for ``season preview`` and ``season batch``. Nothing is written.

The same season, date and arguments always give the same answer: the solver is limited by the
work it does, never by time.
"""

from __future__ import annotations

import copy
from collections.abc import Collection, Mapping, Sequence
from datetime import date
from typing import Any

from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tournament_scheduler.participation.shortages import club_shortages, open_shortages
from tournament_scheduler.participation.targets import SEASON_SCOPE, split_date_for
from tournament_scheduler.placement.extra_tournaments import ShortageKey, build_extra_tournament_problem
from tournament_scheduler.placement.extra_tournaments_cpsat import (
    OVER,
    ExtraTournament,
    ExtraTournamentSolution,
    solve_extra_tournaments,
)
from tournament_scheduler.planning.candidate_participation_checks import (
    evaluate_candidate_participation,
    manual_participation_placements,
)
from tournament_scheduler.planning.half import tournament_half
from tournament_scheduler.season.request_constraints import active_request_constraints
from tournament_scheduler.season.state import canonical_state_revision
from tournament_scheduler.shape.identity import allocate_tournament_id

from .batch import batch_maintenance
from .batch_new_tournament import ADD_TOURNAMENT, apply_new_tournament, used_tournament_ids
from .extra_tournament_ice import free_ice
from .extra_tournament_review import Review, RuledOut, review_proposal
from .scenario import SCENARIO_SCHEMA
from .shared import _resolve_plan_problem
from .slot_snapshot import PinnedSeasonService, assert_unchanged, evidence_token
from .slot_windows import clock

DEFAULT_MAX_NEW = 10
DEFAULT_MAX_PER_HOST = 3
#: Shorter rest than this is a regression that a person must accept, so it is not proposed by default.
DEFAULT_REST_DAYS = 14
#: CP-SAT work units for one solve. A whole season needs a few; the rest is margin.
DEFAULT_WORK = 20.0
#: Solves before the search gives up on finding a proposal that the dry-run accepts.
MAX_ROUNDS = 6
START_STEP_MINUTES = 30


def search_extra_tournaments(
    service,
    *,
    season: str,
    after: str | None = None,
    age_group: str | None = None,
    hosts: Collection[str] = (),
    include_unconfirmed_hosts: bool = False,
    max_new: int = DEFAULT_MAX_NEW,
    max_per_host: int = DEFAULT_MAX_PER_HOST,
    rest_days: int = DEFAULT_REST_DAYS,
    window_start: str = "09:00",
    window_end: str = "20:00",
    work: float = DEFAULT_WORK,
) -> dict[str, Any]:
    """Propose one set of extra tournaments that leaves as few missing places as possible."""

    if min(max_new, max_per_host, rest_days) < 1 or work <= 0:
        raise ValueError("The limits on tournaments, rest days and work must be positive")
    cutoff = date.fromisoformat(after) if after else date.today()
    snapshot = service.load(season)
    token = evidence_token(snapshot)
    schedule, decisions = snapshot.schedule, snapshot.decisions
    revision = canonical_state_revision(schedule, decisions)
    problem = _resolve_plan_problem(schedule, None, decisions)
    if problem is None or not problem.get("teams"):
        raise SeasonStateError("The search needs the promoted verification context with the registered teams")
    # A misspelled filter would look like "nothing to do".
    for name, wanted, known in (("host club", hosts, problem.get("clubs") or {}),
                                ("age group", [age_group] if age_group else [], problem.get("age_groups") or [])):
        if unknown := sorted(set(wanted) - set(known)):
            raise SeasonStateError(f"Unknown {name}: {', '.join(unknown)}")

    plan = schedule.get("plan") or {}
    ice, left_out = free_ice(
        plan, problem, after=cutoff, hosts=hosts or problem["clubs"], window=(window_start, window_end),
        include_unconfirmed=include_unconfirmed_hosts)
    before = {key: places for key, places in _shortages(plan, problem).items() if age_group in (None, key[1])}
    split = split_date_for(problem, plan.get("tournaments") or [])
    halves = {str(tournament_half(day, split)) for _, day in ice}
    wanted = {key: places for key, places in before.items() if key[2] in halves or (halves and key[2] == SEASON_SCOPE)}

    pinned = PinnedSeasonService(snapshot)

    def solve(ruled_out: Collection[RuledOut]) -> ExtraTournamentSolution:
        return solve_extra_tournaments(
            build_extra_tournament_problem(
                plan, problem, shortages=wanted, free_ice=ice, constraints=active_request_constraints(decisions),
                gap_days=rest_days, start_step=START_STEP_MINUTES, ruled_out=ruled_out),
            max_new=max_new, max_per_host=max_per_host, work=work)

    def judge(solution: ExtraTournamentSolution) -> tuple[list[dict[str, Any]], Review]:
        operations = _operations(solution.tournaments, used_tournament_ids(plan, decisions))
        dry_run = _dry_run(pinned, season, revision, operations)
        return operations, review_proposal(solution.tournaments, operations, dry_run, rest_days=rest_days)

    ruled_out: set[RuledOut] = set()
    solution, rounds = solve(ruled_out), 1
    # Only the first solve sees every choice, so only its bound holds for every proposal.
    least_missing = solution.proven_least_missing
    operations, review = judge(solution)
    while not review.accepted and review.ruled_out - ruled_out and rounds < MAX_ROUNDS:
        ruled_out |= review.ruled_out
        solution, rounds = solve(ruled_out), rounds + 1
        operations, review = judge(solution)

    candidate = copy.deepcopy(plan)
    for operation in operations:
        apply_new_tournament(candidate, operation, problem=problem)
    left = _shortages(candidate, problem)
    rows = [_row(key, places, left.get(key, 0), key in wanted, solution, least_missing)
            for key, places in sorted(before.items())]
    assert_unchanged(service, season, snapshot, token)
    return {
        "season": season,
        "canonical_state_revision": revision,
        "considered_after": cutoff.isoformat(),
        "filters": {"age_group": age_group, "hosts": sorted(hosts)},
        "limits": {
            "max_new": max_new, "max_per_host": max_per_host, "rest_days": rest_days, "work": work,
            "window": {"start": window_start, "end": window_end},
            "include_unconfirmed_hosts": include_unconfirmed_hosts,
        },
        "hosts_without_evidence": left_out,
        "status": solution.status,
        "rounds": rounds,
        "ruled_out_choices": len(ruled_out),
        "missing_before": sum(before.values()),
        "missing_after": sum(row["missing_after"] for row in rows),
        # For the shortages that can still change, within the limits above.
        "missing_in_reach": sum(wanted.values()),
        "proven_least_missing_in_reach": least_missing,
        "places_over_target": _goal(solution, OVER),
        "shortages": rows,
        "tournaments": [_describe(item, operation) for item, operation
                        in zip(solution.tournaments, operations, strict=True)],
        "review": review.report,
        "scenario": _scenario(operations),
    }


def _shortages(plan: Mapping[str, Any], problem: Mapping[str, Any]) -> dict[ShortageKey, int]:
    rows = manual_participation_placements(evaluate_candidate_participation(plan, problem), problem, set())
    return {(row["club"], row["age_group"], row["scope"]): row["missing"] for row in open_shortages(club_shortages(rows))}


def _operations(tournaments: tuple[ExtraTournament, ...], used: set[str]) -> list[dict[str, Any]]:
    operations = []
    for item in tournaments:
        tournament_id = allocate_tournament_id(used)
        used.add(tournament_id)
        operations.append({
            "op": ADD_TOURNAMENT,
            "tournament_id": tournament_id,
            "age_group": item.site.age_group,
            "host_club": item.site.host_club,
            "arena": item.site.arena,
            "date": item.site.day.isoformat(),
            "start_time": clock(item.start),
            "teams": [team[1] for team in item.teams],
        })
    return operations


def _dry_run(pinned, season: str, revision: str, operations: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    if not operations:
        return None
    return batch_maintenance(
        pinned, season=season, operations=list(operations), scope=[op["tournament_id"] for op in operations],
        request_id="extra-tournament-search", actor="extra-tournament-search", dry_run=True,
        expected_revision=revision, include_booked_fairness=False)


def _scenario(operations: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not operations:
        return None
    return {"schema": SCENARIO_SCHEMA, "scope": [op["tournament_id"] for op in operations], "operations": operations}


def _describe(item: ExtraTournament, operation: Mapping[str, Any]) -> dict[str, Any]:
    return {
        **{key: value for key, value in operation.items() if key != "op"},
        "end_time": clock(item.start + item.site.minutes),
        "needs_host_confirmation": not item.site.confirmed,
    }


def _row(key: ShortageKey, before: int, after: int, in_reach: bool, solution: ExtraTournamentSolution,
         least_missing: int | None) -> dict[str, Any]:
    row = {"club": key[0], "age_group": key[1], "scope": key[2], "missing": before, "missing_after": after}
    if after:
        row["reason"] = (
            "no_free_ice_left_in_period" if not in_reach
            else "search_limit" if least_missing is None or solution.missing_places != least_missing
            else "no_better_proposal_within_limits")
    return row


def _goal(solution: ExtraTournamentSolution, name: str) -> int | None:
    return next((int(goal["objective_value"]) for goal in solution.goals
                 if goal["name"] == name and "objective_value" in goal), None)


__all__ = [
    "DEFAULT_MAX_NEW", "DEFAULT_MAX_PER_HOST", "DEFAULT_REST_DAYS", "DEFAULT_WORK", "search_extra_tournaments",
]
