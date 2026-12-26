"""A tournament that has been played keeps its placement and roster unless an operator corrects it."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from tests.test_consequence_preview import SEASON, _write
from tournament_scheduler.application.canonical_season import played_lock
from tournament_scheduler.application.canonical_season.batch import batch_maintenance
from tournament_scheduler.application.canonical_season.move_summary import summarize_move_dry_run
from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService
from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tournament_scheduler.season.completed_tournaments import played_tournament_changes

PLAYED, COMING = "u10-a", "u10-b"  # 2026-10-03 and 2026-10-10
CANCEL = [{"op": "cancel", "tournament_id": PLAYED, "reason": "too few teams came"}]


@pytest.fixture
def service(tmp_path: Path, monkeypatch) -> CanonicalSeasonService:
    monkeypatch.setattr(played_lock, "current_day", lambda: date(2026, 10, 4))
    _write(tmp_path / "season")
    return CanonicalSeasonService(root=tmp_path / "season", write_gate=lambda: None)


def _tournament(service: CanonicalSeasonService, tournament_id: str) -> dict:
    return next(t for t in service.load(SEASON).schedule["plan"]["tournaments"] if t["id"] == tournament_id)


def _batch(service: CanonicalSeasonService, **kwargs) -> dict:
    return batch_maintenance(
        service, season=SEASON, scope=[PLAYED], request_id="club-mail", operations=CANCEL, actor="tester", **kwargs
    )


@pytest.mark.parametrize("change", [{"date": "2026-10-11"}, {"start_time": "12:00"}])
def test_a_played_tournament_cannot_be_moved_and_the_preview_says_so(service, change) -> None:
    before = _tournament(service, PLAYED)
    preview = summarize_move_dry_run(service, season=SEASON, tournament_id=PLAYED, **change)
    assert preview["verdict"]["applicable"] is False
    assert "played_tournament_changed" in {reason["code"] for reason in preview["reasons"]}
    with pytest.raises(SeasonStateError, match="was played on 2026-10-03.*--played-correction"):
        service.move_tournament(season=SEASON, tournament_id=PLAYED, **change)
    assert _tournament(service, PLAYED) == before


def test_a_team_cannot_leave_a_played_tournament(service) -> None:
    with pytest.raises(SeasonStateError, match="changes its participants"):
        service.remove_participant(
            season=SEASON, tournament_ids=[PLAYED], remove_team_label="Echo 1", reconcile_withdrawal=True,
            request_id="club-mail", actor="tester",
        )


def test_nothing_can_be_moved_to_a_day_already_past(service) -> None:
    with pytest.raises(SeasonStateError, match="a day already past"):
        service.move_tournament(season=SEASON, tournament_id=COMING, date="2026-10-02")


def test_a_coming_tournament_still_moves(service) -> None:
    service.move_tournament(season=SEASON, tournament_id=COMING, date="2026-10-17")
    assert _tournament(service, COMING)["date"] == "2026-10-17"


def test_today_is_not_played_yet() -> None:
    before = {"tournaments": [{"id": "t", "date": "2026-10-04", "start_time": "10:00", "teams": []}]}
    after = {"tournaments": [{**before["tournaments"][0], "start_time": "11:00"}]}
    assert played_tournament_changes(before, after, date(2026, 10, 4)) == []
    assert [row["fields"] for row in played_tournament_changes(before, after, date(2026, 10, 5))] == [["start_time"]]


def test_the_commit_refuses_a_writer_that_checked_nothing(service) -> None:
    snapshot = service.load(SEASON)
    plan = snapshot.schedule["plan"]
    plan = {**plan, "tournaments": [t for t in plan["tournaments"] if t["id"] != PLAYED]}
    with pytest.raises(SeasonStateError, match="Refusing canonical commit"):
        service._commit(snapshot.with_schedule({**snapshot.schedule, "plan": plan}))
    assert _tournament(service, PLAYED)


def test_an_operator_can_correct_what_was_recorded_with_a_reason(service) -> None:
    blocked = _batch(service, dry_run=True)
    assert blocked["verdict"]["checks"]["played_tournaments_unchanged"] is False
    with pytest.raises(SeasonStateError, match="needs a reason"):
        _batch(service, dry_run=True, played_correction=" ")

    reason = "It was called off on the day"
    preview = _batch(service, dry_run=True, played_correction=reason)
    assert preview["verdict"]["checks"]["played_tournaments_unchanged"] is True
    assert [row["tournament_id"] for row in preview["played_tournament_changes"]] == [PLAYED]
    assert preview["reviewed_token"] != blocked["reviewed_token"]


def test_a_ban_on_a_past_day_is_refused(service) -> None:
    with pytest.raises(SeasonStateError, match="already past"):
        service.add_banned_date(season=SEASON, date="2026-10-03", request_id="club-mail")


def test_an_applied_correction_is_written_with_its_reason(service) -> None:
    reason = "It was called off on the day"
    token = _batch(service, dry_run=True, played_correction=reason)["verdict"]["review"]["token"]
    accepted = {
        "played_correction": reason, "accept_reviewed_consequences": token, "accept_regression_reason": "it happened",
    }
    preview = _batch(service, dry_run=True, **accepted)
    assert preview["verdict"]["blockers"] == []
    with pytest.raises(SeasonStateError, match="no longer matches the preview"):
        _batch(service, **{**accepted, "played_correction": None}, expected_token=preview["reviewed_token"])

    assert _batch(service, **accepted, expected_token=preview["reviewed_token"])["committed"] is True
    assert _tournament(service, PLAYED)["cancelled"] is True
    assert service.load(SEASON).decisions["history"][-1]["details"]["played_correction"] == reason
