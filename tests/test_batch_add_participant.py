"""``add_participant``: a registered team takes an open place through the canonical batch."""

from __future__ import annotations

import copy

import pytest

from tests.shortage_support import FIRST, SEASON, THIRD, files, leave_open_place, make_season
from tournament_scheduler.application.canonical_season.batch import batch_maintenance
from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tournament_scheduler.publication.baseline import PARTICIPANT_SEPARATOR
from tournament_scheduler.publication.mutation_history import replay_recorded_mutations

ADD = {"op": "add_participant", "tournament_id": THIRD, "add_team": "E1"}


def _batch(service, operation, **options):
    return batch_maintenance(service, season=SEASON, operations=[operation], scope=[operation["tournament_id"]],
                             request_id="fill-place", actor="tester", **options)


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
