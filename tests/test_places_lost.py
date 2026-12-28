"""A team may not lose its place to another club unless somebody decided it."""

from __future__ import annotations

import pytest

from tests.shortage_support import FIRST, SEASON, files, make_season
from tournament_scheduler.application.canonical_season.batch import batch_maintenance
from tournament_scheduler.application.canonical_season.places_lost import places_lost
from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError

TAKE_PLACE = {"op": "replace_participant", "tournament_id": FIRST, "remove_team": "X1", "add_team": "E1"}
LOST = {"club": "X", "label": "X1", "age_group": "U10"}


@pytest.fixture
def season(tmp_path):
    return make_season(tmp_path, "E")


def _batch(service, operation, **options):
    return batch_maintenance(service, season=SEASON, operations=[operation], scope=[operation["tournament_id"]],
                             request_id="late-team", actor="tester", **options)


def _replace(service, **options):
    return service.replace_participant(season=SEASON, tournament_id=FIRST, remove_team_label="X1",
                                       add_team_label="E1", **options)


def test_a_batch_that_takes_a_place_for_a_late_team_is_refused_without_a_reason(season):
    before = files(season)
    preview = _batch(season, TAKE_PLACE, dry_run=True)
    assert [LOST.items() <= team.items() for team in preview["places_lost"]] == [True]
    assert preview["verdict"]["applicable"] is False
    assert preview["verdict"]["checks"]["places_lost_explained"] is False
    assert any("X1 (X, U10) goes from" in blocker for blocker in preview["verdict"]["blockers"])
    with pytest.raises(SeasonStateError, match="ask the operator"):
        _batch(season, TAKE_PLACE, expected_revision=preview["before_canonical_revision"],
               expected_token=preview["reviewed_token"])
    assert files(season) == before


def test_the_reason_is_stored_with_the_change(season):
    operation = {**TAKE_PLACE, "removal_reason": "X asked to leave"}
    preview = _batch(season, operation, dry_run=True)
    assert preview["verdict"]["applicable"] is True, preview["verdict"]
    _batch(season, operation, expected_revision=preview["before_canonical_revision"],
           expected_token=preview["reviewed_token"])
    details = season.load(SEASON).decisions["history"][-1]["details"]
    assert details["replacements"][0]["removal_reason"] == "X asked to leave"


def test_a_single_replacement_needs_a_note_that_says_who_decided(season):
    preview = _replace(season, dry_run=True)
    assert [team["label"] for team in preview["replacement"]["places_lost"]] == ["X1"]
    before = files(season)
    with pytest.raises(SeasonStateError, match="X1 .* ask the operator"):
        _replace(season, note=" ")
    assert files(season) == before
    _replace(season, note="X asked to leave")
    assert files(season) != before


def _plan(*rosters):
    return {"tournaments": [
        {"id": str(number), "age_group": "U8", "teams": [{"club": label[0], "label": label} for label in roster]}
        for number, roster in enumerate(rosters)
    ]}


@pytest.mark.parametrize(("after", "lost"), [
    (_plan(["A2", "B1"], ["A1", "C1"]), []),  # another team of the same club
    (_plan(["C1", "B1"], ["A1", "A1"]), []),  # a new place in another tournament
    (_plan(["C1", "B1"], ["A1", "C1"]), ["A1"]),
])
def test_only_a_club_that_ends_with_fewer_places_loses_one(after, lost):
    before = _plan(["A1", "B1"], ["A1", "C1"])
    assert [team["label"] for team in places_lost(before, after, [("A", "A1", "U8")])] == lost
