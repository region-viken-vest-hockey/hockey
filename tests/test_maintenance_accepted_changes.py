"""The bounded repair search keeps accepted changes and names the ones that block it."""

from __future__ import annotations

import copy
from typing import Any

import pytest

pytest.importorskip("ortools", reason="OR-Tools is the optional cpsat extra")

from tests.test_cpsat_maintenance import DATES, U11, _roster, _scenario, _starved_scope, _team, _tournament
from tournament_scheduler.participation.deviation_repair import enumerate_participation_deviation_repairs
from tournament_scheduler.participation.withdrawals import (
    SCOPE_AGE_GROUP,
    SCOPE_TOURNAMENT,
    WITHDRAWN_INELIGIBLE_FIELD,
    WITHDRAWN_TEAMS_FIELD,
)
from tournament_scheduler.repair.accepted_change_blockers import AcceptedChangeBlockers
from tournament_scheduler.repair.sibling_search import solve_sibling_swaps
from tournament_scheduler.season.change_protections import protection_violations
from tournament_scheduler.stage3.cpsat_maintenance import solve_maintenance_problem
from tournament_scheduler.stage3.maintenance_problem import build_participant_maintenance_problem

IDS = [f"t{index}" for index in range(5)]


def _change(kind: str, tournament_id: str, club: str, **extra: Any) -> dict[str, Any]:
    return {
        "id": f"{kind}:{tournament_id}:{club}",
        "kind": kind,
        "status": "active",
        "team": {"club": club, "label": f"{club} 1", "age_group": U11},
        "tournament_id": tournament_id,
        **extra,
    }


def _solve(candidate: dict[str, Any], problem: dict[str, Any], **scope: Any) -> tuple[Any, Any]:
    maintenance = build_participant_maintenance_problem(candidate, problem, age_groups=[U11], **scope)
    return maintenance, solve_maintenance_problem(maintenance, candidate, problem)


def _blocking(maintenance: Any, solved: Any, candidate: dict[str, Any], problem: dict[str, Any]) -> set[str]:
    refusal = AcceptedChangeBlockers(maintenance, candidate, problem).refusal(
        solved.status, offers=lambda _result, _verification: True
    )
    return {violation["protection_id"] for violation in refusal.get("blocking_change_protections", [])}


def _missing(candidate: dict[str, Any], club: str) -> list[str]:
    return [tournament_id for tournament_id in IDS if club not in _roster(candidate, tournament_id)]


def test_problem_carries_accepted_changes_only_for_rosters_that_may_change() -> None:
    changes = [
        _change("must_participate", "t0", "A"),
        _change("must_participate", "t2", "B"),
        _change("must_not_participate", "t2", "E"),
        _change("must_participate", "t3", "C", status="released"),
        _change("placement_field", "t4", "", field="date", value="2025-01-01"),
    ]
    candidate, problem = _scenario(change_protections=changes)
    maintenance = build_participant_maintenance_problem(
        candidate, problem, age_groups=[U11], tournament_ids=["t2", "t3", "t4"]
    )
    assert maintenance.required_teams == {"t2": (f"B:B 1:{U11}",)}
    assert maintenance.barred_teams == {"t2": (f"E:E 1:{U11}",)}
    reordered = {**problem, "change_protections": changes[::-1]}
    again = build_participant_maintenance_problem(
        candidate, reordered, age_groups=[U11], tournament_ids=["t2", "t3", "t4"]
    )
    assert again.to_dict()["required_teams"] == maintenance.to_dict()["required_teams"]
    assert maintenance.fingerprint() != maintenance.keeping(candidate, {}).fingerprint()


def test_team_that_an_accepted_change_took_out_is_not_put_back() -> None:
    candidate, problem = _scenario()
    _maintenance, free = _solve(candidate, problem)
    entered = [t for t in _missing(candidate, "E") if t not in _missing(free.candidate, "E")]
    assert entered

    problem["change_protections"] = [_change("must_not_participate", entered[0], "E")]
    _maintenance, kept = _solve(candidate, problem)
    assert kept.has_candidate
    assert "E" not in _roster(kept.candidate, entered[0])
    assert protection_violations(kept.candidate, problem) == []
    assert len(_missing(kept.candidate, "E")) < len(_missing(candidate, "E"))


def test_provider_names_the_changes_that_the_repair_without_them_would_undo() -> None:
    candidate, problem = _scenario()
    problem["change_protections"] = [
        _change("must_not_participate", tournament_id, "E") for tournament_id in _missing(candidate, "E")
    ] + [_change("must_participate", "t0", "A")]

    result = enumerate_participation_deviation_repairs(candidate, problem, allow_search=True, scope=_starved_scope())

    assert result["options"] == []
    (refusal,) = result["rejected_candidates"]
    assert refusal["reason"] == "blocked_by_accepted_changes"
    named = {violation["protection_id"] for violation in refusal["blocking_change_protections"]}
    assert named
    assert named <= {f"must_not_participate:{tournament_id}:E" for tournament_id in _missing(candidate, "E")}

    # Releasing exactly the named changes, and nothing else, must give a repair. Each one is needed.
    def options_after_releasing(released: set[str]) -> list[Any]:
        kept = [change for change in problem["change_protections"] if change["id"] not in released]
        again = {**problem, "change_protections": kept}
        return enumerate_participation_deviation_repairs(
            candidate, again, allow_search=True, scope=_starved_scope()
        )["options"]

    assert options_after_releasing(named)
    assert all(not options_after_releasing(named - {name}) for name in named)


def test_changes_are_not_named_when_releasing_them_alone_does_not_help() -> None:
    """The answer without any accepted change may help for reasons that the named ones do not explain."""
    candidate, problem = _scenario()
    problem["change_protections"] = [
        _change("must_not_participate", tournament_id, "E") for tournament_id in _missing(candidate, "E")
    ]
    maintenance, solved = _solve(candidate, problem)
    judged: list[Any] = []

    def only_the_first_answer_helps(result: Any, _verification: Any) -> bool:
        judged.append(result)
        return len(judged) == 1

    blockers = AcceptedChangeBlockers(maintenance, candidate, problem)
    assert blockers.refusal(solved.status, offers=only_the_first_answer_helps) == {}
    assert len(judged) == 2


def test_sibling_plan_that_the_provider_would_refuse_blames_no_accepted_change() -> None:
    candidate, problem, scope = _two_siblings()
    problem["change_protections"] = [_change("must_participate", tournament_id, "A") for tournament_id in IDS]
    blocked = solve_sibling_swaps(candidate, problem, **scope, offers=lambda _plan: False)
    assert blocked.status == "unchanged"
    assert blocked.blocked == {}


def test_accepted_change_that_is_not_in_the_way_is_not_blamed() -> None:
    entry = {"club": "E", "label": "E 1", "age_group": U11, "scope": SCOPE_AGE_GROUP, "tournament_ids": []}
    entries = [{**entry, "effective_from": ""}]
    candidate, problem = _scenario(**{WITHDRAWN_TEAMS_FIELD: entries, WITHDRAWN_INELIGIBLE_FIELD: entries})
    problem["change_protections"] = [_change("must_participate", "t0", "A")]
    result = enumerate_participation_deviation_repairs(candidate, problem, allow_search=True, scope=_starved_scope())
    assert result["options"] == []
    assert all("blocking_change_protections" not in entry for entry in result["rejected_candidates"])


def test_impossible_accepted_changes_are_infeasible_and_named() -> None:
    """Both an unknown team that must play and a pair of changes that contradict each other."""
    candidate, problem = _scenario()
    unknown = copy.deepcopy(problem)
    unknown["change_protections"] = [_change("must_participate", "t2", "Z")]
    maintenance, solved = _solve(candidate, unknown)
    assert solved.status == "infeasible"
    assert _blocking(maintenance, solved, candidate, unknown) == {"must_participate:t2:Z"}

    problem["change_protections"] = [
        _change("must_participate", "t2", "A"),
        _change("must_not_participate", "t2", "A"),
    ]
    maintenance, solved = _solve(candidate, problem)
    assert solved.status == "infeasible"
    assert len(_blocking(maintenance, solved, candidate, problem)) == 1


def test_a_team_that_is_absent_does_not_have_to_play_after_an_accepted_change() -> None:
    absent = {"club": "D", "label": "D 1", "age_group": U11, "scope": SCOPE_TOURNAMENT, "tournament_ids": ["t2"]}
    candidate, problem = _scenario(
        parallel_games={U11: 2}, **{WITHDRAWN_TEAMS_FIELD: [absent], WITHDRAWN_INELIGIBLE_FIELD: [absent]}
    )
    row = next(t for t in candidate["tournaments"] if t["id"] == "t2")
    row["teams"] = [team for team in row["teams"] if team["club"] != "D"]
    problem["change_protections"] = [_change("must_participate", tournament_id, "D") for tournament_id in ("t2", "t1")]
    assert protection_violations(candidate, problem) == []
    maintenance, solved = _solve(candidate, problem)
    assert maintenance.required_teams == {"t1": (f"D:D 1:{U11}",)}
    assert solved.status != "infeasible"


def _two_siblings() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Club A has two teams, and only the first one plays."""
    second = {"club": "A", "label": "A 2", "age_group": U11}
    teams = [_team("A"), second, _team("B"), _team("C"), _team("D")]
    _candidate, problem = _scenario()
    problem["teams"] = teams
    rosters = [copy.deepcopy(team) for team in teams if team != second]
    candidate = {
        "tournaments": [_tournament(name, date, copy.deepcopy(rosters)) for name, date in zip(IDS, DATES)]
    }
    return candidate, problem, {"club": "A", "age_group": U11, "tournament_ids": IDS}


def test_sibling_search_keeps_accepted_changes_and_names_blockers() -> None:
    candidate, problem, scope = _two_siblings()
    found = solve_sibling_swaps(candidate, problem, **scope, offers=lambda _plan: True)
    assert found.status == "solved"

    problem["change_protections"] = [_change("must_participate", tournament_id, "A") for tournament_id in IDS]
    blocked = solve_sibling_swaps(candidate, problem, **scope, offers=lambda _plan: True)
    assert blocked.status == "unchanged"
    assert blocked.blocked["reason"] == "blocked_by_accepted_changes"
    named = {violation["tournament_id"] for violation in blocked.blocked["blocking_change_protections"]}
    assert named
    assert named <= {swap["tournament_id"] for swap in found.swaps}
