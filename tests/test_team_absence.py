"""One team is absent from one tournament: the others play without it and the season stays valid."""

from __future__ import annotations

import pytest

from tests.shortage_support import FIRST, SEASON, THIRD, files, make_season
from tournament_scheduler.application.canonical_season.approvals import approve_tournament
from tournament_scheduler.application.canonical_season.attendance_approvals import renew_approvals
from tournament_scheduler.application.canonical_season.batch import batch_maintenance
from tournament_scheduler.application.canonical_season.shared import _resolve_plan_problem
from tournament_scheduler.application.canonical_season.team_absence import record_team_absence
from tournament_scheduler.application.canonical_season.withdrawal import release_participation_withdrawals
from tournament_scheduler.cli.rvv_cli import main
from tournament_scheduler.infrastructure.canonical_season_store import CanonicalSeasonStore, SeasonStateError
from tournament_scheduler.participation.tournament_shape import tournament_shape
from tournament_scheduler.participation.withdrawals import team_identity
from tournament_scheduler.planning.verification import verify_final_candidate
from tournament_scheduler.season.state import canonical_state_revision


def _absent(service, team="D2", confirm=None, tournament_id=THIRD):
    return record_team_absence(service, season=SEASON, tournament_id=tournament_id, team=team, reason="Ill",
                               confirm=confirm, actor="tester")


def _batch(service, operation, **options):
    return batch_maintenance(service, season=SEASON, operations=[operation], scope=[operation["tournament_id"]],
                             request_id="other", actor="tester", **options)


def _teams(service, tournament_id=THIRD):
    plan = service.load(SEASON).schedule["plan"]
    return [team["label"] for t in plan["tournaments"] if t["id"] == tournament_id for team in t["teams"]]


@pytest.fixture
def season(tmp_path):
    return make_season(tmp_path, "E", "F")


def test_the_team_is_taken_out_and_the_smaller_tournament_is_valid(season):
    before = files(season)
    preview = _absent(season)
    assert files(season) == before
    assert (preview["can_apply"], preview["teams_that_play"]) == (True, ["C1", "C2", "D1"])

    assert _absent(season, confirm=preview["confirm"])["applied"] is True
    after = season.load(SEASON)
    problem = _resolve_plan_problem(after.schedule, None, after.decisions)
    assert _teams(season) == ["C1", "C2", "D1"]
    assert verify_final_candidate(dict(after.schedule["plan"]), problem)["violations"] == []


def test_only_that_tournament_may_have_an_empty_place(season):
    _absent(season, confirm=_absent(season)["confirm"])
    with pytest.raises(SeasonStateError, match="avoidably underfilled"):
        _batch(season, {"op": "remove_participant", "tournament_id": FIRST, "remove_team": "X1"}, dry_run=True)


def test_the_empty_place_can_still_be_filled_but_not_by_the_absent_team(season):
    _absent(season, confirm=_absent(season)["confirm"])
    add = {"op": "add_participant", "tournament_id": THIRD, "add_team": "E1"}
    assert _batch(season, add, dry_run=True)["verdict"]["applicable"] is True
    back = _batch(season, {**add, "add_team": "D2"}, dry_run=True)
    assert "withdrawn_team_participating" in {v["code"] for v in back["verification_result"]["violations"]}


def test_a_team_that_was_brought_in_on_request_can_be_absent_too(season):
    swap = {"op": "replace_participant", "tournament_id": FIRST, "remove_team": "X1", "add_team": "E1",
            "removal_reason": "X asked to leave"}
    preview = _batch(season, swap, dry_run=True)
    _batch(season, swap, expected_revision=preview["before_canonical_revision"], expected_token=preview["reviewed_token"])
    code = _absent(season, "E1", tournament_id=FIRST)["confirm"]
    assert _absent(season, "E1", code, FIRST)["applied"] is True
    # The protection of that request must not block the next change of another tournament.
    assert _batch(season, {"op": "move", "tournament_id": THIRD, "date": "2026-10-17"}, dry_run=True)[
        "change_protection_violations"] == []


def test_the_team_comes_back_when_the_absence_is_released(season):
    _absent(season, confirm=_absent(season)["confirm"])
    release_participation_withdrawals(season, season=SEASON, request_id=f"absent-{THIRD}-d2", restore_participants=True,
                                      actor="tester", note="Well again")
    assert sorted(_teams(season)) == ["C1", "C2", "D1", "D2"]


def test_a_team_is_absent_or_gone_but_not_both(season):
    operation = {"op": "remove_participant", "tournament_id": THIRD, "remove_team": "D2", "absent": True}
    with pytest.raises(SeasonStateError, match="not both"):
        _batch(season, {**operation, "reconcile_withdrawal": True}, dry_run=True)


@pytest.mark.parametrize(("registered", "absent", "teams", "rounds"), [(16, 0, 8, 5), (16, 1, 7, 5), (16, 2, 6, 5), (7, 1, 6, 5)])
def test_an_absence_lowers_the_size_of_the_tournament_and_not_the_pool(registered, absent, teams, rounds):
    problem = {"withdrawn_tournament_teams": [
        {"scope": "tournament", "tournament_ids": ["t1"], "club": "A", "label": f"A{n}", "age_group": "U7"}
        for n in range(absent)
    ]}

    def shape(tournament_id):
        return tournament_shape(problem, tournament_id, "U7", "2027-01-23", registered_count=registered,
                                configured_rounds=5, parallel_game_capacity=4)

    assert (shape("t1").effective_team_count, shape("t1").effective_round_count) == (teams, rounds)
    assert shape("t2").effective_team_count == min(registered, 8)


def test_the_command_says_who_plays_and_what_is_left_to_do(season, capsys):
    command = ["season", "team-absent", "--season", SEASON, "--root", str(season.store.root),
               "--tournament-id", THIRD, "--team", "D2", "--reason", "Ill"]
    assert main(command) == 0
    preview = capsys.readouterr().out
    assert "These 3 teams play: C1, C2, D1" in preview and "Nothing is changed yet" in preview
    assert main([*command, "--confirm", preview.split("--confirm ")[1].split()[0]]) == 0
    assert "Publish the season" in capsys.readouterr().out


def test_a_locked_team_list_allows_the_absence_and_stays_locked_for_the_others(season):
    approve_tournament(season, season=SEASON, tournament_id=THIRD, actor="tester", participants_locked=True)
    swap = {"op": "replace_participant", "tournament_id": THIRD, "remove_team": "D2", "add_team": "E1"}
    assert _locked(_batch(season, swap, dry_run=True))

    assert _absent(season, confirm=_absent(season)["confirm"])["applied"] is True
    after = season.load(SEASON).decisions["decisions"][THIRD]
    assert (after["status"], after["participants_locked"]) == ("approved", True)
    assert _locked(_batch(season, {**swap, "remove_team": "D1"}, dry_run=True))
    assert _locked(_batch(season, {"op": "add_participant", "tournament_id": THIRD, "add_team": "E1"}, dry_run=True))


def _locked(report):
    return "canonical_participants_locked" in {item["code"] for item in report["lock_violations"]}


def _forget_placement_fingerprint(service):
    """An approval written before approvals recorded what they said about the placement."""
    snapshot = service.load(SEASON)
    decisions = snapshot.decisions
    del decisions["decisions"][THIRD]["approved_placement_fingerprint"]
    decisions["canonical_state_revision"] = canonical_state_revision(snapshot.schedule, decisions)
    CanonicalSeasonStore(service.store.root).write(snapshot)


@pytest.mark.parametrize("legacy", [False, True])
@pytest.mark.parametrize("locked", [False, True])
def test_the_approval_lasts_through_the_absence_and_the_return(season, legacy, locked):
    approve_tournament(season, season=SEASON, tournament_id=THIRD, actor="tester", participants_locked=locked)
    if legacy:
        _forget_placement_fingerprint(season)

    def state():
        record = season.load(SEASON).decisions["decisions"][THIRD]
        return record["status"], record["placement_locked"], record["participants_locked"]

    _absent(season, confirm=_absent(season)["confirm"])
    assert state() == ("approved", True, locked)
    release_participation_withdrawals(season, season=SEASON, request_id=f"absent-{THIRD}-d2", restore_participants=True,
                                      actor="tester", note="Well again")
    assert sorted(_teams(season)) == ["C1", "C2", "D1", "D2"]
    assert state() == ("approved", True, locked)


def test_an_approval_that_was_no_longer_valid_is_not_renewed(season):
    snapshot = season.load(SEASON)
    plan = snapshot.schedule["plan"]
    row = next(t for t in plan["tournaments"] if t["id"] == THIRD)
    smaller = {"tournaments": [{**row, "teams": [team for team in row["teams"] if team["label"] != "D2"]}]}
    gone = {THIRD: {team_identity(next(team for team in row["teams"] if team["label"] == "D2"), "U10")}}
    outdated = {"decisions": {THIRD: {"status": "approved", "participants_locked": True, "approved_fingerprint": "old"}}}
    assert renew_approvals(outdated, plan, smaller, gone) == (outdated, set())


def test_two_teams_must_be_left_to_play(season):
    for team in ("D2", "D1"):
        _absent(season, team, _absent(season, team)["confirm"])
    assert _teams(season) == ["C1", "C2"]
    before = files(season)
    preview = _absent(season, "C2")
    assert (preview["can_apply"], preview["confirm"]) == (False, None)
    assert "Cancel the tournament instead" in preview["blocked_by"][0]
    with pytest.raises(SeasonStateError):
        _absent(season, "C2", "12345678")
    assert files(season) == before
