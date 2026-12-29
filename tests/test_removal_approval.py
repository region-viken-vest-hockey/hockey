"""Before publication teams may be moved freely; afterwards each removal needs an approval."""

from __future__ import annotations

import pytest

from tests.shortage_support import FIRST, SEASON, files, make_season
from tournament_scheduler.application.canonical_season.batch import batch_maintenance
from tournament_scheduler.application.canonical_season.removal_approval import (
    batch_removals,
    teams_have_their_schedule,
    teams_removed,
)
from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tournament_scheduler.publication.baseline import projection_from_canonical_schedule
from tournament_scheduler.season.state import canonical_state_revision

REPLACE = {"op": "replace_participant", "tournament_id": FIRST, "remove_team": "X1", "add_team": "E1"}
PUBLISHED = {"season_lifecycle": {"state": "published_sealed"}}
REASON = {"removal_reason": "the operator approved it"}


@pytest.fixture
def planned(tmp_path):
    return make_season(tmp_path, "E")


@pytest.fixture
def published(planned):
    snapshot = planned.load(SEASON)
    projection = projection_from_canonical_schedule(snapshot.schedule)
    planned.seal_published_season(
        season=SEASON, publication_id="first", published_at="2026-09-01T10:00:00+00:00", actor="tester",
        canonical_revision=canonical_state_revision(snapshot.schedule, snapshot.decisions),
        published_projection=projection, publication_canonical_projection=projection, materializations=[],
    )
    return planned


def _batch(service, operation, **options):
    return batch_maintenance(service, season=SEASON, operations=[operation], scope=[operation["tournament_id"]],
                             request_id="late-team", actor="tester", **options)


def _apply(service, operation):
    preview = _batch(service, operation, dry_run=True)
    return _batch(service, operation, expected_revision=preview["before_canonical_revision"],
                  expected_token=preview["reviewed_token"])


def _replace(service, **options):
    return service.replace_participant(season=SEASON, tournament_id=FIRST, remove_team_label="X1",
                                       add_team_label="E1", **options)


def test_before_publication_a_team_can_be_replaced_without_an_approval(planned):
    preview = _batch(planned, REPLACE, dry_run=True)
    assert [team["label"] for team in preview["teams_removed"]] == ["X1"]
    assert preview["verdict"]["applicable"] is True, preview["verdict"]
    assert _apply(planned, REPLACE)["committed"] is True


def test_before_publication_a_single_replacement_needs_no_note(planned):
    before = files(planned)
    _replace(planned)
    assert files(planned) != before


def test_a_published_season_refuses_a_removal_that_nobody_approved(published):
    before = files(published)
    preview = _batch(published, REPLACE, dry_run=True)
    assert preview["verdict"]["applicable"] is False
    assert preview["verdict"]["checks"]["removals_approved"] is False
    assert any(f"X1 (X, U10) leaves {FIRST}" in blocker for blocker in preview["verdict"]["blockers"])
    with pytest.raises(SeasonStateError, match="ask the operator to approve"):
        _apply(published, REPLACE)
    assert files(published) == before


def test_the_approval_is_stored_with_the_change(published):
    _apply(published, {**REPLACE, **REASON})
    details = published.load(SEASON).decisions["history"][-1]["details"]
    assert details["operations"][0]["removal_reason"] == REASON["removal_reason"]


def test_a_single_replacement_in_a_published_season_needs_a_note(published):
    assert [team["label"] for team in _replace(published, dry_run=True)["replacement"]["teams_removed"]] == ["X1"]
    before = files(published)
    with pytest.raises(SeasonStateError, match="X1 .* ask the operator"):
        _replace(published, note=" ")
    assert files(published) == before
    _replace(published, note="the operator approved it")
    assert files(published) != before


def _plan(*rosters, cancelled=()):
    return {"tournaments": [
        {"id": str(number), "date": "2027-01-17", "age_group": "U8", "cancelled": number in cancelled,
         "teams": [{"club": label[0], "label": label} for label in roster]}
        for number, roster in enumerate(rosters)
    ]}


BEFORE = _plan(["A1", "B1"], ["C1", "D1"])


@pytest.mark.parametrize(("after", "operations"), [
    # Another team of the same club is also a team that had planned to play.
    (_plan(["A2", "B1"], ["C1", "D1"]),
     [{"op": "replace_participant", "tournament_id": "0", "remove_team": "A1", "add_team": "A2"}]),
    (_plan(["E1", "B1"], ["C1", "D1"]),
     [{"op": "remove_participant", "tournament_id": "0", "remove_team": "A1"},
      {"op": "add_participant", "tournament_id": "0", "add_team": "E1"}]),
    (_plan(["C1", "B1"], ["A1", "D1"]),
     [{"op": "swap_participants", "tournament_a": "0", "team_a": "A1", "tournament_b": "1", "team_b": "C1"}]),
])
def test_every_way_to_take_a_team_out_needs_an_approval(after, operations):
    assert batch_removals(BEFORE, after, {}, operations)[1] == []
    assert len(batch_removals(BEFORE, after, PUBLISHED, operations)[1]) == 1
    approved = [{**operations[0], **REASON}, *operations[1:]]
    assert batch_removals(BEFORE, after, PUBLISHED, approved)[1] == []


@pytest.mark.parametrize("why", ["absent", "reconcile_withdrawal"])
def test_an_absence_or_a_withdrawal_is_its_own_reason(why):
    operation = {"op": "remove_participant", "tournament_id": "0", "remove_team": "A1", why: True}
    assert batch_removals(BEFORE, _plan(["B1"], ["C1", "D1"]), PUBLISHED, [operation])[1] == []


def test_a_cancelled_tournament_and_an_added_team_are_not_removals():
    assert teams_removed(BEFORE, _plan(["A1", "B1", "E1"], ["C1", "D1"], cancelled=(1,))) == []


def test_reopened_planning_does_not_take_back_the_schedules_that_teams_have():
    assert teams_have_their_schedule({"season_lifecycle": {"state": "promoted", "published_baseline": {"x": 1}}})
    assert not teams_have_their_schedule({"season_lifecycle": {"state": "promoted"}})
