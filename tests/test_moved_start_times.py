"""An agreed start time gives way when the tournament moves to another day, and only then."""

from __future__ import annotations

import pytest

from tests.shortage_support import SEASON, THIRD, make_season
from tournament_scheduler.application.canonical_season.batch import batch_maintenance
from tournament_scheduler.application.canonical_season.move_summary import (
    render_move_summary_lines,
    summarize_move_dry_run,
)
from tournament_scheduler.application.canonical_season.moved_start_times import outdated_start_times
from tournament_scheduler.application.canonical_season.placements import move_tournament
from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tournament_scheduler.season.change_protections import active_change_protections

NEW_DAY = "2026-10-25"


@pytest.fixture
def season(tmp_path):
    """The start of the third tournament is an accepted change."""
    service = make_season(tmp_path)
    move_tournament(service, season=SEASON, tournament_id=THIRD, start_time="13:00", request_id="agreed", actor="t")
    assert _protected(service) == {"start_time": "13:00"}
    return service


def _protected(service):
    records = active_change_protections(service.load(SEASON).decisions)
    return {item["field"]: item["value"] for item in records if item["tournament_id"] == THIRD}


def _move(service, **change):
    return move_tournament(service, season=SEASON, tournament_id=THIRD, request_id="new", actor="t", **change)


def _batch(service, **options):
    return batch_maintenance(
        service, season=SEASON, scope=[THIRD], request_id="new", actor="t",
        operations=[{"op": "move", "tournament_id": THIRD, "date": NEW_DAY, "start_time": "15:00"}], **options)


def test_the_agreed_time_still_holds_on_the_agreed_day(season):
    with pytest.raises(SeasonStateError, match="undo an accepted change"):
        _move(season, start_time="15:00")


def test_a_move_to_another_day_protects_the_new_time_instead(season):
    _move(season, date=NEW_DAY, start_time="15:00")
    decisions = season.load(SEASON).decisions
    assert _protected(season) == {"date": NEW_DAY, "start_time": "15:00"}
    [old] = [item for item in decisions["change_protections"] if item["status"] == "released"]
    assert (old["value"], old["released_by"], old["release_reason"]) == ("13:00", "t", f"{THIRD} moved to another day")
    [outdated] = decisions["history"][-1]["details"]["outdated_start_times"]
    assert (outdated["start_time"], outdated["request_id"]) == ("13:00", "agreed")


def test_a_batch_does_the_same_and_says_so_in_the_preview(season):
    preview = _batch(season, dry_run=True)
    assert preview["verdict"]["checks"]["change_protection_acceptable"] is True
    assert [item["start_time"] for item in preview["outdated_start_times"]] == ["13:00"]
    assert _protected(season) == {"start_time": "13:00"}
    _batch(season, expected_revision=preview["before_canonical_revision"], expected_token=preview["reviewed_token"])
    assert _protected(season) == {"date": NEW_DAY, "start_time": "15:00"}


def test_a_time_that_is_kept_stays_protected(season):
    _move(season, date=NEW_DAY)
    assert _protected(season) == {"date": NEW_DAY, "start_time": "13:00"}


def test_an_agreed_day_does_not_give_way(season):
    _move(season, date=NEW_DAY, start_time="15:00")
    with pytest.raises(SeasonStateError, match="undo an accepted change"):
        _move(season, date="2026-11-01", start_time="10:00")


def test_the_preview_tells_the_operator(season):
    summary = summarize_move_dry_run(
        season, season=SEASON, tournament_id=THIRD, date=NEW_DAY, start_time="15:00", request_id="new")
    assert "the start 13:00 was agreed for 2026-10-18, so it no longer applies" in "\n".join(
        render_move_summary_lines(summary))


def test_a_tournament_that_is_gone_from_the_plan_releases_nothing(season):
    snapshot = season.load(SEASON)
    assert outdated_start_times(snapshot.schedule["plan"], {"tournaments": []}, snapshot.decisions) == []
