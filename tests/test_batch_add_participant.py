"""``add_participant``: a registered team takes an open place through the canonical batch."""

from __future__ import annotations

import copy

import pytest

from tests.shortage_support import FIRST, SEASON, THIRD, files, leave_open_place, make_season
from tournament_scheduler.application.canonical_season.batch import batch_maintenance
from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tournament_scheduler.participation.targets import LATE_ENTRY_KEY
from tournament_scheduler.publication.baseline import PARTICIPANT_SEPARATOR
from tournament_scheduler.publication.mutation_history import replay_recorded_mutations

ADD = {"op": "add_participant", "tournament_id": THIRD, "add_team": "E1"}


REMOVE_X = {"op": "remove_participant", "tournament_id": FIRST, "remove_team": "X1"}
ADD_FIRST = {**ADD, "tournament_id": FIRST}


def _batch(service, *operations, **options):
    return batch_maintenance(service, season=SEASON, operations=list(operations),
                             scope=sorted({operation["tournament_id"] for operation in operations}),
                             request_id="fill-place", actor="tester", **options)


def _replace(tournament_id, remove, add):
    return {"op": "replace_participant", "tournament_id": tournament_id, "remove_team": remove, "add_team": add,
            "removal_reason": f"{remove} asked to leave"}


def _team(club):
    return {"club": club, "label": f"{club}1", "age_group": "U10"}


@pytest.fixture
def season(tmp_path):
    service = make_season(tmp_path, "E")
    leave_open_place(service, THIRD, "D2")
    return service


def test_the_team_joins_and_everyone_plays_everyone(season):
    preview = _batch(season, ADD, dry_run=True)
    assert preview["verdict"]["applicable"] is True, preview["verdict"]
    assert [item["added_team"]["label"] for item in preview["additions"]] == ["E1"]
    assert {"E|E1|U10", "C|C1|U10"} <= set(preview["team_consequences"])

    result = _batch(season, ADD, expected_revision=preview["before_canonical_revision"],
                    expected_token=preview["reviewed_token"])
    assert result["committed"] is True
    after = season.load(SEASON)
    target = next(t for t in after.schedule["plan"]["tournaments"] if t["id"] == THIRD)
    assert [team["label"] for team in target["teams"]] == ["C1", "C2", "D1", "E1"]
    assert len({frozenset((game["home"], game["away"])) for game in target["games"]}) == 6
    assert after.decisions["history"][-1]["details"]["additions"][0]["tournament_id"] == THIRD


def test_a_team_that_was_added_on_request_stays_protected(season):
    preview = _batch(season, ADD, dry_run=True)
    _batch(season, ADD, expected_revision=preview["before_canonical_revision"], expected_token=preview["reviewed_token"])
    undo = {"op": "replace_participant", "tournament_id": THIRD, "remove_team": "E1", "add_team": "Y1"}
    report = _batch(season, undo, dry_run=True)
    assert report["verdict"]["checks"]["change_protection_acceptable"] is False


@pytest.mark.parametrize(("change", "message"), [
    ({"add_team": "NOPE"}, "not a registered"),
    ({"add_team": "C1"}, "already participates"),
    ({"tournament_id": "no-such"}, "no-such"),
    ({"add_team": ""}, "add_team"),
])
def test_an_addition_without_one_clear_meaning_is_refused(season, change, message):
    before = files(season)
    with pytest.raises(SeasonStateError, match=message):
        _batch(season, {**ADD, **change}, dry_run=True)
    assert files(season) == before


def test_a_full_tournament_takes_no_more_teams(season):
    report = _batch(season, {**ADD, "tournament_id": FIRST}, dry_run=True)
    assert report["verdict"]["applicable"] is False


@pytest.mark.parametrize("operation", [
    ADD,
    {"op": "replace_participant", "tournament_id": FIRST, "remove_team": "X1", "add_team": "E1"},
    {"op": "remove_participant", "tournament_id": FIRST, "remove_team": "X1", "reconcile_withdrawal": True},
])
def test_a_dry_run_leaves_the_loaded_season_as_it_was(season, operation):
    snapshot = season.load(SEASON)
    before = copy.deepcopy((snapshot.schedule, snapshot.decisions))

    class Loaded:
        def load(self, _season):
            return snapshot

    _batch(Loaded(), operation, dry_run=True)
    assert (snapshot.schedule, snapshot.decisions) == before


@pytest.mark.parametrize("operations", [
    [REMOVE_X, ADD_FIRST],
    [ADD_FIRST, REMOVE_X],
    [_replace(FIRST, "X1", "E1")],
])
def test_removing_one_team_and_adding_another_is_judged_as_a_replacement(tmp_path, operations):
    report = _batch(make_season(tmp_path, "E"), *operations, dry_run=True)
    assert report["verdict"]["applicable"] is True, report["verdict"]


@pytest.mark.parametrize("operations", [
    [REMOVE_X, ADD_FIRST, _replace(THIRD, "D1", "X1")],
    [_replace(THIRD, "D1", "X1"), ADD_FIRST, REMOVE_X],
    [REMOVE_X, ADD_FIRST, _replace(THIRD, "D1", "F1")],
    [REMOVE_X, ADD_FIRST, _replace(FIRST, "Y1", "F1"), {**ADD, "add_team": "Y1"}],
    [REMOVE_X, ADD_FIRST, {**ADD, "add_team": "X1"}],
    [ADD, _replace(FIRST, "X1", "F1")],
])
def test_every_team_that_is_brought_in_is_judged(tmp_path, operations):
    service = make_season(tmp_path, "E", "F")
    if any(operation["op"] == "add_participant" and operation["tournament_id"] == THIRD for operation in operations):
        leave_open_place(service, THIRD, "D2")
    report = _batch(service, *operations, dry_run=True)
    judged = {key.split("|")[1] for key in report["team_consequences"]}
    assert {operation["add_team"] for operation in operations if "add_team" in operation} <= judged


def test_a_team_moved_too_close_to_its_other_tournament_is_blocked(tmp_path):
    service = make_season(tmp_path, "E")
    report = _batch(service, {"op": "move", "tournament_id": THIRD, "date": "2026-09-26"}, REMOVE_X, ADD_FIRST,
                    _replace(THIRD, "D1", "X1"), dry_run=True)
    codes = {item["code"] for item in report["team_consequences"]["X|X1|U10"]["material_regressions"]}
    assert "more_gaps_under_7_days" in codes
    assert report["verdict"]["checks"]["consequences_acceptable"] is False


@pytest.mark.parametrize(("operations", "protected"), [
    ([ADD, _replace(THIRD, "E1", "F1")], [("F1", "must_participate")]),
    ([_replace(THIRD, "D1", "E1"), {**ADD, "add_team": "D1"}], [("E1", "must_participate")]),
    ([_replace(FIRST, "X1", "E1"), _replace(FIRST, "E1", "F1")],
     [("F1", "must_participate"), ("X1", "must_not_participate")]),
])
def test_a_safe_preview_of_chained_changes_can_be_applied(tmp_path, operations, protected):
    service = make_season(tmp_path, "E", "F")
    if operations[0]["tournament_id"] == THIRD:
        leave_open_place(service, THIRD, "D2")
    preview = _batch(service, *operations, dry_run=True)
    assert preview["verdict"]["applicable"] is True, preview["verdict"]
    assert [(item["team"]["label"], item["kind"]) for item in preview["protections_to_add"]] == protected
    result = _batch(service, *operations, expected_revision=preview["before_canonical_revision"],
                    expected_token=preview["reviewed_token"])
    assert result["committed"] is True


def test_a_tournament_cannot_be_changed_and_cancelled_in_one_batch(season):
    with pytest.raises(SeasonStateError, match="cancelled and restored or changed"):
        _batch(season, ADD, {"op": "cancel", "tournament_id": THIRD, "reason": "no ice"}, dry_run=True)


def test_a_team_cannot_play_before_it_enters_the_season(tmp_path):
    service = make_season(tmp_path, {**_team("E"), LATE_ENTRY_KEY: "2026-11-01"})
    leave_open_place(service, THIRD, "D2")
    with pytest.raises(SeasonStateError, match="2026-11-01"):
        _batch(service, ADD, dry_run=True)


@pytest.mark.parametrize(("operations", "expected"), [
    (["remove_participant", "add_participant"], {"K", "E"}),
    (["add_participant", "remove_participant"], {"K"}),
])
def test_history_replay_follows_the_order_of_the_batch(operations, expected):
    key = {club: PARTICIPANT_SEPARATOR.join(_team(club).values()) for club in "KE"}
    start = [key["K"], key["E"]] if operations[0] == "remove_participant" else [key["K"]]
    record = {"tournament_id": "t1", "age_group": "U10"}
    seed = {"t1": {"id": "t1", "date": "2026-09-12", "start_time": "10:00", "duration_minutes": 120,
                   "end_time": "12:00", "arena": "Arena A", "host_club": "K", "age_group": "U10",
                   "participants": start}}
    history = [{"event": "batch_maintenance", "details": {
        "operations": [{"op": name} for name in operations],
        "removals": [{**record, "removed_team": _team("E")}], "additions": [{**record, "added_team": _team("E")}],
    }}]
    projection, _ = replay_recorded_mutations(seed, history)
    assert set(projection["t1"]["participants"]) == {key[club] for club in expected}


def test_history_replay_repeats_the_addition():
    keep, new = (PARTICIPANT_SEPARATOR.join(team) for team in (("K", "K1", "U10"), ("E", "E1", "U10")))
    seed = {"t1": {
        "id": "t1", "date": "2026-09-12", "start_time": "10:00", "duration_minutes": 120, "end_time": "12:00",
        "arena": "Arena A", "host_club": "K", "age_group": "U10", "participants": [keep],
    }}
    history = [{"event": "batch_maintenance", "details": {"additions": [{
        "tournament_id": "t1", "age_group": "U10", "added_team": {"club": "E", "label": "E1", "age_group": "U10"},
    }]}}]
    projection, applied = replay_recorded_mutations(seed, history)
    assert set(projection["t1"]["participants"]) == {keep, new}
    assert [item["event"] for item in applied] == ["batch_addition"]
