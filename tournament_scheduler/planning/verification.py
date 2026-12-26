"""Strict final verification layered on the stable planning contract.

The planning-contract verifier remains the planner-neutral contract used
during search. This module adds final/export-only checks that must not affect
optimizer semantics: tournament minimum size, generated game integrity, and
publication readiness.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from itertools import combinations
from typing import Any, Mapping

from tournament_scheduler.hosting.representation import constituent_clubs
from tournament_scheduler.shape.effective_shape import compute_effective_tournament_shape
from tournament_scheduler.shape.guest_slots import capacity_places, has_open_guest_slots
from tournament_scheduler.shape.limited_rounds import minimum_same_club_games_for_limited_rounds
from tournament_scheduler.models import Team
from tournament_scheduler.participation.withdrawals import withdrawn_team_count_for_tournament
from tournament_scheduler.season.exception_policy import (
    classify_candidate_violations,
    reclassify_accepted_exceptions,
)
from tournament_scheduler.planning.readiness import publication_readiness
from tournament_scheduler.planning.contract import verify_candidate as _verify_candidate
from tournament_scheduler.rules.catalog import annotate_violations

MIN_TEAMS_PER_TOURNAMENT = 3


def _add(
    violations: list[dict[str, Any]],
    code: str,
    message: str,
    tournament_id: str,
) -> None:
    violations.append(
        {"code": code, "message": message, "tournament_id": tournament_id}
    )


def _check_games(
    tournament: dict[str, Any],
    problem: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Check that exported games match the configured tournament game contract."""
    tid = str(tournament.get("id") or "?")
    labels = [
        str(team.get("label") or "")
        for team in (tournament.get("teams") or [])
        if isinstance(team, dict)
    ]
    violations: list[dict[str, Any]] = []

    if any(not label for label in labels) or len(labels) != len(set(labels)):
        _add(
            violations,
            "game_integrity_ambiguous_participants",
            f"Tournament {tid} has missing or duplicate participant labels",
            tid,
        )
        return violations

    age_group = str(tournament.get("age_group") or "")
    # While a guest place is still open the pairings against that unknown team
    # cannot exist yet, so the games are explicitly provisional: participant
    # and round integrity of the games that DO exist is still verified, but a
    # missing pair or an unfinished round count is not a defect until the
    # slot is filled (or released).
    provisional = has_open_guest_slots(tournament)
    rounds_per_tournament = (problem or {}).get("rounds_per_tournament") or {}
    raw_rounds = rounds_per_tournament.get(age_group)
    configured_rounds: int = raw_rounds if isinstance(raw_rounds, int) else 0
    limited_rounds = configured_rounds > 0
    expected_limited_rounds = configured_rounds
    if limited_rounds and problem is not None:
        registered_count = sum(
            1
            for team in problem.get("teams", []) or []
            if isinstance(team, dict) and str(team.get("age_group") or "") == age_group
        )
        # A recorded season/age-group withdrawal durably reduces the *eligible*
        # shape pool without rewriting the registered roster. The generator and
        # `planning.contract.verify_candidate` already derive the effective round
        # count from that reduced pool; the final round-count check must use the
        # same eligible-pool projection or a legitimate withdrawal is reported
        # as a `configured_round_count_mismatch` at export/audit time.
        registered_count = max(
            0,
            registered_count
            - withdrawn_team_count_for_tournament(
                problem, tid, age_group, tournament.get("date")
            ),
        )
        shape = compute_effective_tournament_shape(
            age_group,
            registered_count,
            configured_rounds=configured_rounds,
            parallel_game_capacity=((problem.get("parallel_games") or {}).get(age_group)),
        )
        expected_limited_rounds = shape.effective_round_count
    expected = {tuple(sorted(pair)) for pair in combinations(labels, 2)}
    actual: Counter[tuple[str, str]] = Counter()
    used_by_round: dict[int, set[str]] = defaultdict(set)
    same_club_count = 0
    team_by_label = {
        str(team.get("label") or ""): team
        for team in (tournament.get("teams") or [])
        if isinstance(team, dict)
    }

    for index, game in enumerate(tournament.get("games") or [], start=1):
        if not isinstance(game, dict):
            _add(
                violations,
                "invalid_game_record",
                f"Tournament {tid} game #{index} is not an object",
                tid,
            )
            continue

        home = str(game.get("home") or "")
        away = str(game.get("away") or "")
        if home == away or home not in labels or away not in labels:
            _add(
                violations,
                "game_team_not_participant",
                f"Tournament {tid} game #{index} has invalid teams {home!r}/{away!r}",
                tid,
            )
            continue

        actual[(away, home) if away < home else (home, away)] += 1
        home_team = team_by_label.get(home, {})
        away_team = team_by_label.get(away, {})
        home_club = str(home_team.get("club") or "")
        away_club = str(away_team.get("club") or "")
        # A guest is not part of the RVV club-clustering picture, so a guest
        # sharing a club name with an RVV participant is not a same-club game.
        if (
            not home_team.get("guest")
            and not away_team.get("guest")
            and home_club
            and away_club
            and set(constituent_clubs(home_club)) & set(constituent_clubs(away_club))
        ):
            same_club_count += 1
        round_number = game.get("round_number")
        if not isinstance(round_number, int) or round_number <= 0:
            _add(
                violations,
                "invalid_game_round",
                f"Tournament {tid} game #{index} has invalid round_number",
                tid,
            )
            continue

        if (
            home in used_by_round[round_number]
            or away in used_by_round[round_number]
        ):
            _add(
                violations,
                "team_double_booked_in_round",
                f"Tournament {tid} round {round_number} schedules one team twice",
                tid,
            )
        used_by_round[round_number].update((home, away))

    missing = expected - set(actual)
    repeated = {pair: count for pair, count in actual.items() if count > 1}
    parallel_limit = ((problem or {}).get("parallel_games") or {}).get(age_group)
    if isinstance(parallel_limit, int) and parallel_limit > 0:
        for round_number, used in used_by_round.items():
            games_in_round = sum(
                1
                for game in (tournament.get("games") or [])
                if isinstance(game, dict) and game.get("round_number") == round_number
            )
            if games_in_round > parallel_limit:
                _add(
                    violations,
                    "parallel_capacity_exceeded",
                    f"Tournament {tid} round {round_number} has {games_in_round} game(s); "
                    f"capacity is {parallel_limit}",
                    tid,
                )
    if limited_rounds:
        actual_rounds = {g.get("round_number") or 0 for g in (tournament.get("games") or []) if isinstance(g, dict)}
        if not provisional and actual_rounds and max(actual_rounds) != expected_limited_rounds:
            _add(
                violations,
                "configured_round_count_mismatch",
                f"Tournament {tid} has {max(actual_rounds)} round(s); expected {expected_limited_rounds} "
                f"for configured {configured_rounds}",
                tid,
            )
        if problem is not None:
            parallel = ((problem.get("parallel_games") or {}).get(age_group) or 1)
            teams = [
                Team(
                    club=str(t.get("club") or ""),
                    label=str(t.get("label") or ""),
                    age_group=age_group,
                )
                for t in (tournament.get("teams") or [])
                if isinstance(t, dict)
            ]
            min_same = minimum_same_club_games_for_limited_rounds(
                teams,
                int(parallel),
                int(expected_limited_rounds or configured_rounds),
            )
            if not provisional and same_club_count > min_same:
                _add(
                    violations,
                    "avoidable_same_club_matchup",
                    f"Tournament {tid} has {same_club_count} same-club game(s); minimum is {min_same}",
                    tid,
                )
    elif missing and not provisional:
        _add(
            violations,
            "round_robin_missing_pair",
            f"Tournament {tid} is missing {len(missing)} required matchup(s)",
            tid,
        )
    if repeated:
        _add(
            violations,
            "round_robin_duplicate_pair",
            f"Tournament {tid} repeats {len(repeated)} matchup(s)",
            tid,
        )
    return violations


def _reclassify_accepted_booking_floor(
    problem: Mapping[str, Any] | None,
    candidate: Mapping[str, Any],
    violations: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Reclassify governing-floor violations for source-confirmed bookings.

    Thin compatibility wrapper over the shared policy owner
    :func:`tournament_scheduler.season.exception_policy.reclassify_accepted_exceptions`:
    the planning verifier stays strict, while an exact, fact-matching accepted
    booking interval is never blocked by the governing floor. The floor is
    slot-search only (ADR 0005 rule 4), so it is not surfaced as a finding;
    playing-round shortfalls remain durable feasibility findings.
    """

    classified = reclassify_accepted_exceptions(problem, candidate, violations)
    return classified["accepted_exceptions"], classified["blocking_violations"]


def verify_final_candidate(
    candidate: dict[str, Any],
    problem: dict[str, Any] | None = None,
    reference_date: str | None = None,
) -> dict[str, Any]:
    """Run base verification plus final minimum-size and game-integrity checks."""
    result = dict(_verify_candidate(candidate, problem))
    # Effective-shape rule: `verify_candidate` now only raises `bye_team_not_allowed`
    # for an avoidable bye/underscheduling shape (the registered pool could
    # support a bigger no-bye shape) -- a genuine input-constrained
    # adaptation is reported separately as `input_constrained_shapes` and is
    # never in `violations`. Final verification must therefore keep, not
    # discard, this violation instead of blanket-stripping it as before.
    violations = [dict(item) for item in (result.get("violations") or [])]

    registered_by_age: Counter[str] = Counter()
    if problem is not None:
        registered_by_age.update(
            str(team.get("age_group") or "")
            for team in (problem.get("teams") or [])
            if isinstance(team, dict) and team.get("age_group")
        )

    for tournament in candidate.get("tournaments") or []:
        if not isinstance(tournament, dict) or tournament.get("cancelled"):
            continue
        tid = str(tournament.get("id") or "?")
        age_group = str(tournament.get("age_group") or "")
        team_count = capacity_places(tournament)
        if (
            registered_by_age.get(age_group, 0) >= MIN_TEAMS_PER_TOURNAMENT
            and team_count < MIN_TEAMS_PER_TOURNAMENT
        ):
            _add(
                violations,
                "tournament_under_minimum",
                f"Tournament {tid} has {team_count} team(s); minimum is {MIN_TEAMS_PER_TOURNAMENT}",
                tid,
            )
        violations.extend(_check_games(tournament, problem))

    accepted_floor_findings, violations = _reclassify_accepted_booking_floor(
        problem, candidate, violations
    )
    result["booking_feasibility_warnings"] = accepted_floor_findings
    result["violations"] = violations
    annotate_violations(result["violations"])
    result["ok"] = not violations
    readiness = publication_readiness(result, reference_date)
    result["publication_readiness"] = readiness
    result["publishable"] = readiness["publishable"]
    return result


def verify_canonical_candidate(
    candidate: Mapping[str, Any],
    problem: Mapping[str, Any] | None = None,
    *,
    base_verifier: Any | None = None,
    baseline_verification: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify a promoted-season candidate against effective canonical evidence.

    Canonical maintenance/search evaluates changes relative to a state that may
    already contain explicitly accepted, source-backed booking intervals.  Those
    unchanged exact intervals must be classified the same way as findings and
    export: as booking-feasibility follow-up, not as newly introduced hard
    placement failures.  New, stale or materially changed intervals remain hard
    failures because :func:`accepted_booking_interval_evidence` requires an
    exact current interval and tournament-facts match.

    When the caller supplies the authoritative baseline verification, the
    shared baseline-aware policy owner's verdict is folded into ``ok`` and the
    structured ``violation_classification`` is included, so direct mutation,
    dry-run, repair adoption and bounded search all gate on the same admission
    decision instead of reporting it as a separate diagnostic.
    """

    verifier = base_verifier or _verify_candidate
    result = dict(verifier(candidate, problem))
    violations = [dict(item) for item in (result.get("violations") or [])]
    accepted_floor_findings, violations = _reclassify_accepted_booking_floor(
        problem, candidate, violations
    )
    result["booking_feasibility_warnings"] = accepted_floor_findings
    result["violations"] = violations
    annotate_violations(result["violations"])
    result["ok"] = not violations
    if baseline_verification is not None:
        # The baseline and candidate are compared on their *complete* findings:
        # accepted follow-up findings stay in the comparison so an unchanged
        # accepted interval is reported as ``unchanged_accepted`` rather than
        # silently dropped from the candidate view.
        baseline_findings = [
            *list(baseline_verification.get("violations") or []),
            *list(baseline_verification.get("booking_feasibility_warnings") or []),
        ]
        candidate_findings = [*violations, *accepted_floor_findings]
        classification = classify_candidate_violations(
            baseline_findings,
            candidate_findings,
            accepted_exception_violations=accepted_floor_findings,
        )
        result["violation_classification"] = classification
        # The classification is the authoritative admission gate, not a
        # diagnostic: a candidate is admissible exactly when it introduces or
        # worsens nothing and leaves no unchanged unaccepted (or merely
        # improved-but-still-present unaccepted) debt. Folding the verdict into
        # ``ok`` keeps the reported classification and every canonical writer
        # that gates on ``ok`` from ever diverging.
        result["ok"] = bool(classification["acceptable"]) and not violations
    readiness = publication_readiness(result)
    result["publication_readiness"] = readiness
    result["publishable"] = readiness["publishable"]
    return result
