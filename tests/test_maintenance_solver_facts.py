"""The repair solver and its verifier judge a season by the same facts.

A season that is being played has accepted booking exceptions, withdrawn teams,
guest places and tournaments that are over. None of those may make the search
refuse an age group or return a roster that the verifier would refuse.
"""

from __future__ import annotations

import ast
import copy
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("ortools", reason="OR-Tools is the optional cpsat extra")

from tests.test_cpsat_maintenance import U11, _roster, _scenario, _starved_scope, _team
from tests.test_season_maintenance import YEAR, _write_season
from tournament_scheduler.participation.deviation_repair import enumerate_participation_deviation_repairs
from tournament_scheduler.participation.withdrawals import (
    SCOPE_AGE_GROUP,
    WITHDRAWN_INELIGIBLE_FIELD,
    WITHDRAWN_TEAMS_FIELD,
)
from tournament_scheduler.planning.contract import verify_candidate
from tournament_scheduler.repair import adoption_guard
from tournament_scheduler.season import exception_policy
from tournament_scheduler.season.maintenance import season_audit
from tournament_scheduler.stage3.cpsat_maintenance import solve_maintenance_problem
from tournament_scheduler.stage3.maintenance_problem import build_participant_maintenance_problem

_PACKAGE = Path(__file__).resolve().parents[1] / "tournament_scheduler"


def _solve(candidate: dict[str, Any], problem: dict[str, Any]) -> Any:
    maintenance = build_participant_maintenance_problem(candidate, problem, age_groups=[U11])
    return solve_maintenance_problem(maintenance, candidate, problem)


def _codes(candidate: dict[str, Any], problem: dict[str, Any]) -> set[str]:
    return {violation["code"] for violation in verify_candidate(candidate, problem)["violations"]}


def _tournament(candidate: dict[str, Any], tournament_id: str) -> dict[str, Any]:
    return next(t for t in candidate["tournaments"] if t["id"] == tournament_id)


def _drop_team(candidate: dict[str, Any], tournament_id: str, club: str) -> None:
    tournament = _tournament(candidate, tournament_id)
    tournament["teams"] = [team for team in tournament["teams"] if team["club"] != club]
    label = f"{club} 1"
    tournament["games"] = [g for g in tournament["games"] if label not in (g["home"], g["away"])]


def test_no_repair_provider_judges_a_season_with_the_raw_planning_verifier() -> None:
    """The raw verifier fails on every accepted exception, so it would refuse every repair."""
    paths = [
        *(_PACKAGE / "repair").glob("*.py"),
        _PACKAGE / "hosting" / "balance_repair.py",
        _PACKAGE / "participation" / "deviation_repair.py",
        _PACKAGE / "season" / "maintenance.py",
        _PACKAGE / "season" / "findings.py",
        _PACKAGE / "season" / "findings_report.py",
    ]
    offenders = [
        path.name
        for path in paths
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.ImportFrom)
        and (node.module or "").endswith(("planning.contract", "planning.candidate_verification"))
        and any(alias.name == "verify_candidate" for alias in node.names)
    ]
    assert offenders == []


def test_accepted_booking_exception_does_not_hide_every_repair(monkeypatch: pytest.MonkeyPatch) -> None:
    candidate, problem = _scenario(ice_time_minutes={U11: 30})
    raw = verify_candidate(copy.deepcopy(candidate), problem)
    assert {violation["code"] for violation in raw["violations"]} == {"ice_time_governing_minimum"}

    refused = enumerate_participation_deviation_repairs(candidate, problem, allow_search=True, scope=_starved_scope())
    assert refused["options"] == []

    monkeypatch.setattr(
        exception_policy,
        "accepted_exception_identity",
        lambda _problem, tournament: {"tournament_id": tournament["id"], "record_id": "accepted", "interval": {}},
    )
    offered = enumerate_participation_deviation_repairs(candidate, problem, allow_search=True, scope=_starved_scope())
    assert len(offered["options"]) == 1


def test_season_audit_still_lists_an_accepted_booking_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    candidate, problem = _scenario(ice_time_minutes={U11: 30}, round_length_minutes={U11: 40})
    root = tmp_path / "season"
    _write_season(root, candidate, problem)
    monkeypatch.setattr(
        exception_policy,
        "accepted_exception_identity",
        lambda _problem, tournament: {"tournament_id": tournament["id"], "record_id": "accepted", "interval": {}},
    )

    audited: list[dict[str, Any]] = []
    original = adoption_guard.season_wide_audit

    def recording_audit(**arguments: Any) -> dict[str, Any]:
        audited.extend(arguments["findings"])
        return original(**arguments)

    monkeypatch.setattr(adoption_guard, "season_wide_audit", recording_audit)

    season_audit(YEAR, root=root)

    accepted = [item for item in audited if item.get("accepted_booking_interval")]
    assert {item["tournament_id"] for item in accepted} == {item["id"] for item in candidate["tournaments"]}


def test_withdrawn_team_is_never_assigned() -> None:
    entry = {**_team("E"), "scope": SCOPE_AGE_GROUP, "tournament_ids": [], "effective_from": "2025-11-15"}
    candidate, problem = _scenario(**{WITHDRAWN_TEAMS_FIELD: [entry], WITHDRAWN_INELIGIBLE_FIELD: [entry]})

    result = _solve(candidate, problem)

    # E is the starved team, so an unaware solver would put it everywhere.
    solved = result.candidate or candidate
    for tournament_id in ("t3", "t4"):
        assert "E" not in _roster(solved, tournament_id)
    assert "withdrawn_team_participating" not in _codes(solved, problem)


def test_withdrawal_shrinks_the_shape_that_a_roster_is_judged_against() -> None:
    """Four of five registered teams are left, and three-team rosters stay refused."""
    rounds = {"rounds_per_tournament": {U11: 3}, "parallel_games": {U11: 2}}
    candidate, problem = _scenario(**rounds)
    _drop_team(candidate, "t0", "D")
    assert _solve(candidate, problem).status == "infeasible"

    entries = [{**_team(club), "scope": SCOPE_AGE_GROUP, "tournament_ids": [], "effective_from": ""} for club in "DE"]
    problem = {**problem, WITHDRAWN_TEAMS_FIELD: entries, WITHDRAWN_INELIGIBLE_FIELD: entries}
    for tournament in candidate["tournaments"]:
        for club in "DE":
            _drop_team(candidate, tournament["id"], club)
    candidate["tournaments"] = candidate["tournaments"][:3]
    assert "bye_team_not_allowed" not in _codes(candidate, problem)
    assert _solve(candidate, problem).status == "unchanged"


@pytest.mark.parametrize("filled", [False, True])
def test_guest_place_counts_as_a_place_and_the_guest_stays_put(filled: bool) -> None:
    candidate, problem = _scenario()
    guest = {"club": "Guest", "label": "Guest 1", "age_group": U11, "guest": True}
    # t1 omits E; give D's place to a guest.
    _drop_team(candidate, "t1", "D")
    tournament = _tournament(candidate, "t1")
    tournament["guest_slots"] = [{"id": "guest:1", "status": "filled" if filled else "open"}]
    if filled:
        tournament["teams"].append(guest)

    result = _solve(candidate, problem)

    assert result.status == "solved"
    assert result.candidate is not None
    for solved in result.candidate["tournaments"]:
        guests = [team for team in solved["teams"] if team.get("guest")]
        assert guests == ([guest] if filled and solved["id"] == "t1" else [])
    places = {t["id"]: len(t["teams"]) for t in candidate["tournaments"]}
    assert {t["id"]: len(t["teams"]) for t in result.candidate["tournaments"]} == places


@pytest.mark.parametrize("filled", [False, True])
def test_guest_beside_the_whole_registered_pool_is_a_legal_field(filled: bool) -> None:
    """Four registered teams, which is the whole pool, and one guest: the verifier accepts five."""
    candidate, problem = _scenario(rounds_per_tournament={U11: 5}, parallel_games={U11: 4})
    problem["teams"] = [team for team in problem["teams"] if team["club"] != "E"]
    tournament = _tournament(candidate, "t1")
    candidate["tournaments"] = [tournament]
    tournament["guest_slots"] = [{"id": "guest:1", "status": "filled" if filled else "open"}]
    if filled:
        tournament["teams"].append({"club": "Guest", "label": "Guest 1", "age_group": U11, "guest": True})

    assert "bye_team_not_allowed" not in _codes(candidate, problem)
    assert _solve(candidate, problem).status == "unchanged"


def test_irregular_fixed_roster_does_not_block_the_rest_of_the_age_group() -> None:
    """A three-team tournament that is over is history; the solver must work around it."""
    candidate, problem = _scenario(manual_adjustments={"pinned_tournament_ids": ["t0"]})
    _drop_team(candidate, "t0", "D")
    before = copy.deepcopy(_tournament(candidate, "t0"))

    result = _solve(candidate, problem)

    assert result.status == "solved"
    assert result.candidate is not None
    assert _tournament(result.candidate, "t0") == before


def test_solve_is_limited_by_work_and_not_by_the_clock() -> None:
    candidate, problem = _scenario()
    result = _solve(candidate, problem)
    tiers = [tier for half in result.diagnostics["half_diagnostics"] for tier in half["tier_diagnostics"]]
    assert tiers
    assert all("work_budget" in tier and "budget_seconds" not in tier for tier in tiers)
