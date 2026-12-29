"""Before publication teams may be moved freely; afterwards each removal needs an approval."""

from __future__ import annotations

import pytest

from tests.shortage_support import FIRST, SEASON, SECOND, add_fifth_team, files, make_season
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


def _publish(planned):
    snapshot = planned.load(SEASON)
    projection = projection_from_canonical_schedule(snapshot.schedule)
    planned.seal_published_season(
        season=SEASON, publication_id="first", published_at="2026-09-01T10:00:00+00:00", actor="tester",
        canonical_revision=canonical_state_revision(snapshot.schedule, snapshot.decisions),
        published_projection=projection, publication_canonical_projection=projection, materializations=[],
    )
    return planned


@pytest.fixture
def published(planned):
    return _publish(planned)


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


def _refused_without_writing(service, call, message="ask the operator"):
    before = files(service)
    with pytest.raises(SeasonStateError, match=message):
        call()
    assert files(service) == before


@pytest.mark.parametrize("reason", [True, 123, {"approved": False}, ["yes"], "", "  "])
def test_an_approval_that_is_not_text_is_refused(published, reason):
    _refused_without_writing(published, lambda: _apply(published, {**REPLACE, "removal_reason": reason}), "must be text")


@pytest.mark.parametrize("flag", ["absent", "reconcile_withdrawal"])
@pytest.mark.parametrize("value", ["false", "true", 1, {"x": 1}])
def test_a_flag_that_replaces_the_approval_must_be_true_or_false(published, flag, value):
    operation = {"op": "remove_participant", "tournament_id": FIRST, "remove_team": "X1", flag: value}
    _refused_without_writing(published, lambda: _apply(published, operation), f"{flag} must be true or false")


def _swap(service, **options):
    return service.swap_participants(
        season=SEASON, tournament_a_id=FIRST, team_a_label="Y1", tournament_b_id=SECOND, team_b_label="W1", **options)


def _remove(service, **options):
    return service.remove_participant(
        season=SEASON, tournament_ids=[FIRST], remove_team_label="Y1", request_id="leave", **options)


@pytest.mark.parametrize(("change", "part"), [(_replace, "replacement"), (_swap, "swap"), (_remove, "removal")])
def test_each_single_command_asks_only_after_publication(tmp_path, change, part):
    def prepared(name):
        service = make_season(tmp_path / name, "E")
        if part == "removal":
            add_fifth_team(service, FIRST, "E")
        return service

    planned = prepared("planned")
    assert change(planned, dry_run=True)[part]["approval_required"] is False
    before = files(planned)
    change(planned)
    assert files(planned) != before

    published = _publish(prepared("published"))
    assert change(published, dry_run=True)[part]["approval_required"] is True
    _refused_without_writing(published, lambda: change(published))
    change(published, note="the operator approved it")
    assert published.verify_sealed_reconciliation(SEASON)["ok"] is True


def test_a_removal_followed_by_an_addition_is_refused_as_one_batch(published):
    operations = [{"op": "remove_participant", "tournament_id": FIRST, "remove_team": "X1"},
                  {"op": "add_participant", "tournament_id": FIRST, "add_team": "E1"}]
    options = {"season": SEASON, "scope": [FIRST], "request_id": "chain", "actor": "tester"}

    def apply(first):
        chain = [first, operations[1]]
        preview = batch_maintenance(published, operations=chain, dry_run=True, **options)
        return batch_maintenance(published, operations=chain, expected_token=preview["reviewed_token"],
                                 expected_revision=preview["before_canonical_revision"], **options)

    _refused_without_writing(published, lambda: apply(operations[0]))
    assert apply({**operations[0], **REASON})["committed"] is True


def test_a_reopened_season_still_needs_the_approval(published):
    published.reopen_planning(season=SEASON, reason="restructure", confirm_break_published_baseline=True, actor="tester")
    _refused_without_writing(published, lambda: _apply(published, REPLACE))
    _refused_without_writing(published, lambda: _swap(published))
    assert _apply(published, {**REPLACE, **REASON})["committed"] is True
