"""The shortage search proposes rule-checked roster changes and explains what it cannot solve."""

from __future__ import annotations

import json
from datetime import date

import pytest

from tests.shortage_support import FIRST, SEASON, SECOND, THIRD, files, leave_open_place, make_season
from tournament_scheduler.application.canonical_season import shortage_search
from tournament_scheduler.application.canonical_season.batch import batch_maintenance
from tournament_scheduler.application.canonical_season.shortage_search import DEFAULT_MAX_CHANGES, search_shortage_changes
from tournament_scheduler.application.canonical_season.store_facade import approve_tournament
from tournament_scheduler.cli.rvv_cli import main
from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tournament_scheduler.local_api.change_set import MAX_CHANGES

BEFORE_ALL = "2026-09-01"
TAKE_FIRST = {"op": "replace_participant", "tournament_id": FIRST, "remove_team": "X1", "add_team": "E1"}


def _search(service, **options):
    return search_shortage_changes(service, season=SEASON, **{"after": BEFORE_ALL, **options})


def _only(result):
    [row] = result["shortages"]
    return row


def _decided(changes):
    """The proposal after a person said why each team may leave."""
    return [{**change, "removal_reason": "decided"} if "remove_team" in change else change for change in changes]


def test_a_team_without_a_tournament_takes_the_place_of_one_that_has_too_many(tmp_path):
    service = make_season(tmp_path, "E")
    before = files(service)
    result = _search(service)

    assert files(service) == before
    # Kongsberg also plays too much, but hosts that tournament.
    assert result["changes"] == [TAKE_FIRST]
    assert _only(result)["status"] == "solved"
    assert result["complete"] is True
    assert result["steps"][0]["helps"] == [
        {"club": "E", "age_group": "U10", "scope": "before_christmas", "missing_before": 1, "missing_after": 0}]
    assert _search(service) == result

    direct = batch_maintenance(service, season=SEASON, operations=_decided(result["changes"]), scope=[FIRST], request_id="check",
                               actor="tester", dry_run=True, expected_revision=result["canonical_state_revision"])
    assert direct["verdict"]["applicable"] is True


def test_an_open_place_is_used_before_another_team_has_to_leave(tmp_path):
    service = make_season(tmp_path, "E")
    leave_open_place(service, THIRD, "D2")
    result = _search(service, club="E")
    assert result["changes"] == [{"op": "add_participant", "tournament_id": THIRD, "add_team": "E1"}]


def test_all_proposed_changes_pass_together(tmp_path):
    service = make_season(tmp_path, "E", "F")
    result = _search(service)
    assert result["counts"] == {"solved": 2}
    assert len(result["changes"]) == 2
    scope = sorted({change["tournament_id"] for change in result["changes"]})
    report = batch_maintenance(service, season=SEASON, operations=_decided(result["changes"]), scope=scope, request_id="check",
                               actor="tester", dry_run=True)
    assert report["verdict"]["applicable"] is True


@pytest.mark.parametrize("options", [{"after": "2026-09-12"}, {"skip_tournament_ids": [FIRST]}])
def test_played_and_skipped_tournaments_stay_as_they_are(tmp_path, options):
    result = _search(make_season(tmp_path, "E"), **options)
    assert {change["tournament_id"] for change in result["changes"]} == {SECOND}


def test_a_participant_lock_is_respected_and_named(tmp_path):
    service = make_season(tmp_path, "E")
    approve_tournament(season=SEASON, tournament_id=FIRST, root=service.store.root, actor="tester",
                       participants_locked=True)
    result = _search(service)
    assert result["locked_tournament_ids"] == [FIRST]
    assert {change["tournament_id"] for change in result["changes"]} == {SECOND}


def test_a_period_that_is_over_is_only_counted(tmp_path, capsys):
    service = make_season(tmp_path, "E")
    result = _search(service, after="2026-12-13")
    assert (result["shortages"], result["shortage_count"], result["finished_shortage_count"]) == ([], 0, 1)
    assert result["checks"] == 0
    assert _search(service, after="2026-12-12")["finished_shortage_count"] == 0
    assert main(["season", "shortage-candidates", "--season", SEASON, "--root", str(service.store.root),
                 "--after", "2026-12-13"]) == 0
    assert "1 more are from a period that is over" in " ".join(capsys.readouterr().out.split())


def test_no_tournaments_left_that_may_change(tmp_path):
    result = _search(make_season(tmp_path, "E"), after="2026-10-17", skip_tournament_ids=[THIRD])
    assert _only(result)["reason"] == "no_tournaments_left"


def test_too_few_places_says_how_many(tmp_path):
    result = _search(make_season(tmp_path, "E", "F", "G"))
    left = [row for row in result["shortages"] if row["missing_after"]]
    assert [(row["reason"], row["missing_places_in_age_group"]) for row in left] == [("not_enough_places", 1)]


def test_a_refusal_names_the_rules(tmp_path):
    service = make_season(tmp_path)
    service.add_request_constraint(
        season=SEASON, type="team_unavailable", teams=[{"club": "Y", "label": "Y1", "age_group": "U10"}],
        date_from="2026-09-01", date_to="2026-12-31", note="Away", request_id="req-y1", actor="tester")
    leave_open_place(service, FIRST, "Y1")
    row = _only(_search(service))
    assert row["reason"] == "refused_by_rules"
    assert "team_unavailable" in " ".join(row["refused_because"])


def test_a_refused_change_is_tried_again_after_another_one_is_accepted(tmp_path, monkeypatch):
    def refuse_e_until_f_is_in(*args, operations, **options):
        report = batch_maintenance(*args, operations=operations, **options)
        added = {operation.get("add_team") for operation in operations}
        if "E1" in added and "F1" not in added:
            report["verdict"]["applicable"] = False
            report["lock_violations"] = [{"code": "simulated_rule"}]
        return report

    monkeypatch.setattr(shortage_search, "batch_maintenance", refuse_e_until_f_is_in)
    result = _search(make_season(tmp_path, "E", "F"))
    assert [change["add_team"] for change in result["changes"]] == ["F1", "E1"]
    assert result["counts"] == {"solved": 2}


def test_a_limit_is_never_reported_as_no_solution(tmp_path, monkeypatch):
    service = make_season(tmp_path, "E", "F")
    full = _search(service, max_changes=1)
    assert [row.get("reason") for row in full["shortages"]] == [None, "change_limit"]
    assert full["complete"] is False
    monkeypatch.setattr(shortage_search, "MAX_CHECKS", 1)
    stopped = _search(service, club="E")
    assert _only(stopped)["reason"] == "search_limit"
    assert stopped["complete"] is False


@pytest.mark.parametrize(("options", "message"), [
    ({"club": "Nowhere"}, "Nowhere"), ({"age_group": "U99"}, "U99"), ({"skip_tournament_ids": ["no-such"]}, "no-such"),
])
def test_an_unknown_filter_is_refused(tmp_path, options, message):
    with pytest.raises(SeasonStateError, match=message):
        _search(make_season(tmp_path, "E"), **options)


def test_the_default_changes_nothing_that_has_been_played(tmp_path):
    result = search_shortage_changes(make_season(tmp_path, "E"), season=SEASON)
    assert result["considered_after"] == date.today().isoformat()


def test_one_proposal_fits_in_one_change_preview():
    assert DEFAULT_MAX_CHANGES <= MAX_CHANGES


def test_batch_help_names_every_roster_operation(capsys):
    with pytest.raises(SystemExit):
        main(["season", "batch", "--help"])
    text = capsys.readouterr().out
    assert "add_participant" in text and "replace_participant" in text


def test_cli_prints_the_result_without_writing(tmp_path, capsys):
    service = make_season(tmp_path, "E")
    before = files(service)
    arguments = ["season", "shortage-candidates", "--season", SEASON, "--root", str(service.store.root), "--after", BEFORE_ALL]
    assert main([*arguments, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["changes"] == [TAKE_FIRST]
    assert main(arguments) == 0
    assert "E1 joins, X1 leaves" in capsys.readouterr().out
    assert main([*arguments, "--club", "Nowhere"]) == 2
    assert files(service) == before
