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
from tournament_scheduler.booking.calendar_bookings import iter_events
from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tournament_scheduler.season.completed_tournaments import played_tournament_changes

BUSY = {
    "Alfa": [("2026-10-17", "10:00", "13:20"), ("2026-10-03", "10:30", "13:50")],
    "Bravo": [("2026-10-02", "10:00", "13:20")],
}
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
    with pytest.raises(SeasonStateError, match="Refusing canonical change"):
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


# --- a club that confirms a booking ------------------------------------------------------------


@pytest.fixture
def booked_service(service) -> CanonicalSeasonService:
    snapshot = service.load(SEASON)
    snapshot.schedule["verification_context"]["problem"]["club_busy_intervals"] = {
        club: [
            {"date": day, "start": start, "end": end, "availability": "fixed_busy", "calendar_event": "U10 turnering"}
            for day, start, end in events
        ]
        for club, events in BUSY.items()
    }
    service.store.write(snapshot)
    return service


def _booking_set(service, tournament_id: str, day: str, start: str, **kwargs) -> None:
    service.set_manual_booking_assertion(
        season=SEASON, tournament_id=tournament_id, booking_status="booked", reference="club mail",
        stated_date=day, stated_start=start, **kwargs,
    )


def _booking_set_with_end(service, tournament_id: str, day: str, start: str, **kwargs) -> None:
    _booking_set(service, tournament_id, day, start, stated_end="13:50", **kwargs)


def _confirm_event(service, tournament_id: str, day: str, start: str, **kwargs) -> None:
    problem = service.load(SEASON).schedule["verification_context"]["problem"]
    fingerprint = next(e["fingerprint"] for e in iter_events(problem) if (e["date"], e["start"]) == (day, start))
    service.confirm_calendar_booking(
        season=SEASON, event_fingerprint=fingerprint, tournament_id=tournament_id, **kwargs
    )


CONFIRMATIONS = pytest.mark.parametrize("confirm", [_booking_set, _booking_set_with_end, _confirm_event])


@CONFIRMATIONS
@pytest.mark.parametrize(("tournament_id", "day", "reason"), [
    (PLAYED, "2026-10-17", "was played on 2026-10-03"),
    (COMING, "2026-10-02", "a day already past"),
])
@pytest.mark.parametrize("dry_run", [True, False])
def test_a_confirmed_booking_cannot_move_a_tournament_into_or_out_of_the_past(
    booked_service, confirm, tournament_id, day, reason, dry_run
) -> None:
    before = booked_service.load(SEASON).decisions["schedule_fingerprint"], _tournament(booked_service, tournament_id)
    with pytest.raises(SeasonStateError, match=reason):
        confirm(booked_service, tournament_id, day, "10:00", dry_run=dry_run)
    after = booked_service.load(SEASON).decisions["schedule_fingerprint"], _tournament(booked_service, tournament_id)
    assert after == before


@CONFIRMATIONS
def test_a_confirmed_booking_can_correct_the_start_of_a_played_tournament(booked_service, confirm) -> None:
    confirm(booked_service, PLAYED, "2026-10-03", "10:30")
    after = _tournament(booked_service, PLAYED)
    assert (after["date"], after["start_time"]) == ("2026-10-03", "10:30")


def test_each_write_may_change_only_the_facts_it_names() -> None:
    before = {"tournaments": [{"id": "t", "date": "2026-10-03", "start_time": "10:00", "arena": "A", "teams": []}]}
    after = {"tournaments": [{**before["tournaments"][0], "start_time": "11:00", "arena": "B"}]}
    [change] = played_tournament_changes(before, after, date(2026, 10, 4), may_change=played_lock.CONFIRMED_TIME)
    assert change["fields"] == ["arena"]


# --- how long it lasted ------------------------------------------------------------------------


def _set_length(service, tournament_id: str, minutes: int, **kwargs) -> dict:
    return service.set_ice_time_minutes(
        season=SEASON, tournament_id=tournament_id, minutes=minutes, request_id="club-mail", note="club mail", **kwargs
    )


@pytest.mark.parametrize("dry_run", [True, False])
def test_the_length_of_a_played_tournament_is_locked(service, monkeypatch, dry_run) -> None:
    with pytest.raises(SeasonStateError, match="changes its duration_minutes.*booking-set"):
        _set_length(service, PLAYED, 230, dry_run=dry_run)
    assert _set_length(service, COMING, 230, dry_run=dry_run)["changed"] is True

    monkeypatch.setattr(played_lock, "current_day", lambda: date(2026, 10, 1))
    _set_length(service, PLAYED, 230)
    monkeypatch.setattr(played_lock, "current_day", lambda: date(2026, 10, 4))
    with pytest.raises(SeasonStateError, match="changes its duration_minutes"):
        service.clear_ice_time_minutes(season=SEASON, tournament_id=PLAYED, dry_run=dry_run)


def test_the_club_can_still_say_when_a_played_tournament_ended(booked_service) -> None:
    _booking_set(booked_service, PLAYED, "2026-10-03", "10:30", stated_end="14:10")
    overrides = booked_service.load(SEASON).decisions["ice_time_minutes_overrides"]
    assert [(row["tournament_id"], row["minutes"]) for row in overrides if row["status"] == "active"] == [(PLAYED, 220)]
