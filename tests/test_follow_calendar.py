"""Once a tournament is on a trusted club calendar, the plan follows the calendar's time."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from tests.test_published_season_sealing import _current_revision, _problem, _tournament, _write_canonical
from tournament_scheduler.application.canonical_season import played_lock
from tournament_scheduler.application.canonical_season.calendars.follow_calendar import (
    ADOPT_EVENT,
    END_AT_NEXT_EVENT,
    follow_calendar,
)
from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService
from tournament_scheduler.booking.calendar_bookings import booking_status_report
from tournament_scheduler.booking.interval_facts import tournament_occupancy_interval_facts
from tournament_scheduler.cli import calendar_management_command
from tournament_scheduler.cli.rvv_cli import main
from tournament_scheduler.application.canonical_season.shared import _resolve_plan_problem
from tournament_scheduler.infrastructure.canonical_season_store import CanonicalSeasonStore
from tournament_scheduler.publication.projection_guard import tournament_projection
from tournament_scheduler.season.change_protections import active_change_protections, build_move_protections

SEASON = "2026-2027"
TID = "rvv-1"
DAY = "2026-10-11"


def _event(start: str, end: str, title: str) -> dict:
    return {"date": DAY, "start": start, "end": end, "availability": "fixed_busy", "calendar_event": title}


def _write(root: Path, events: list[dict], *, status: str = "known", extra: tuple[dict, ...] = ()) -> Path:
    tournaments = [_tournament(TID, DAY, "10:00", "Alpha Arena", "Alpha"), *extra]
    for item in tournaments:
        labels = [team["label"] for team in item["teams"]]
        item["games"] = [{"home": labels[0], "away": labels[1], "parallel_slot": 0, "round_number": 1}]
    problem = _problem({"tournaments": tournaments})
    problem["start_date"], problem["end_date"] = "2026-09-01", "2027-04-30"
    problem["clubs"] = {"Alpha": "Alpha Arena"}
    problem["round_length_minutes"] = {"U10": 20}
    problem["club_calendar_status"] = {"Alpha": status}
    problem["club_busy_intervals"] = {"Alpha": events}
    _write_canonical(root, tournaments, problem=problem)
    return root


def _publish(root: Path, events: list[dict]) -> None:
    """The club calendar changes after the tournament was planned."""
    store = CanonicalSeasonStore(root)
    snapshot = store.load(SEASON)
    schedule = json.loads(json.dumps(snapshot.schedule))
    schedule["verification_context"]["problem"]["club_busy_intervals"]["Alpha"] = events
    store.write(snapshot.with_schedule(schedule))


def _seal(root: Path) -> None:
    service = CanonicalSeasonService(root=root)
    snapshot = service.load(SEASON)
    projection = tournament_projection(
        snapshot.schedule["plan"], snapshot.schedule["verification_context"]["problem"]
    )
    service.seal_published_season(
        season=SEASON,
        publication_id="2026-09-21T0908",
        canonical_revision=_current_revision(root),
        published_at="2026-09-21T09:14:53+00:00",
        published_projection=projection,
        publication_canonical_projection=projection,
        materializations=[],
        actor="tester",
    )


def _book(root: Path, *args: str) -> None:
    command = ["season", "booking-set", "--season", SEASON, "--root", str(root), "--tournament-id", TID]
    assert main([*command, "--status", "booked", "--reference", "club mail", *args]) == 0


def _follow(root: Path, **kwargs) -> dict:
    return follow_calendar(CanonicalSeasonService(root=root), season=SEASON, actor="tester", **kwargs)


def _facts(root: Path) -> tuple[str, str, str]:
    snapshot = CanonicalSeasonService(root=root).load(SEASON)
    problem = _resolve_plan_problem(snapshot.schedule, None, snapshot.decisions)
    item = next(t for t in snapshot.schedule["plan"]["tournaments"] if t["id"] == TID)
    interval = tournament_occupancy_interval_facts(item, problem)
    report = booking_status_report(problem=problem, plan=snapshot.schedule["plan"], decisions=snapshot.decisions)
    status = next(row["status"] for row in report["tournaments"] if row["tournament_id"] == TID)
    return interval["start_time"], interval["end_time"], status


def test_own_calendar_event_replaces_the_planned_time_on_a_sealed_season(tmp_path) -> None:
    root = _write(tmp_path / "season", [_event("10:15", "11:35", "Serierunde U10"), _event("11:40", "13:00", "U16")])
    _seal(root)
    revision = _current_revision(root)

    preview = _follow(root, dry_run=True)
    assert _current_revision(root) == revision
    result = _follow(root)

    row = result["adjusted"][0]
    assert preview["adjusted"] == result["adjusted"]
    assert row["action"] == ADOPT_EVENT
    assert row["planned"] == {"start": "10:00", "end": "12:00"}
    assert row["calendar"] == {"start": "10:15", "end": "11:35"}
    assert _facts(root) == ("10:15", "11:35", "confirmed_booked")

    settled = _current_revision(root)
    assert _follow(root)["adjusted"] == []
    assert _current_revision(root) == settled


def test_a_played_tournament_keeps_the_time_it_was_recorded_with(tmp_path, monkeypatch) -> None:
    root = _write(tmp_path / "season", [_event("10:15", "11:35", "Serierunde U10")])
    monkeypatch.setattr(played_lock, "current_day", lambda: date(2026, 10, 12))
    result = _follow(root)
    assert (result["adjusted"], result["review"]) == ([], [])
    assert _facts(root)[:2] == ("10:00", "12:00")

    monkeypatch.setattr(played_lock, "current_day", lambda: date(2026, 10, 11))
    assert [row["tournament_id"] for row in _follow(root)["adjusted"]] == [TID]


def test_unstated_end_stops_at_the_next_fixed_event_and_stays_booked(tmp_path) -> None:
    root = _write(tmp_path / "season", [])
    _book(root)
    _publish(root, [_event("11:55", "24:00", "Club fixed ice")])
    _seal(root)

    result = _follow(root)

    assert [(row["action"], row["calendar"]) for row in result["adjusted"]] == [
        (END_AT_NEXT_EVENT, {"start": "10:00", "end": "11:55"})
    ]
    assert _facts(root) == ("10:00", "11:55", "manually_booked")
    history = CanonicalSeasonService(root=root).load(SEASON).decisions["history"][-1]
    assert history["details"]["reference"] == "Club fixed ice 11:55-24:00"
    assert _follow(root)["adjusted"] == []


@pytest.mark.parametrize(
    ("events", "booking", "reason"),
    [
        ([_event("11:55", "13:00", "U16")], ("--stated-start", "10:00", "--stated-end", "12:00"), "another_calendar_event_overlaps"),
        ([_event("11:55", "13:00", "U16")], None, "another_calendar_event_overlaps"),
        ([_event("09:00", "10:30", "U16")], (), "another_calendar_event_overlaps"),
        ([_event("10:05", "13:00", "U16")], (), "too_little_time_before_the_next_calendar_event"),
        ([_event("10:00", "11:55", "U10 turnering")], ("--pin", "--pin-reason", "agreed by phone"), "club_time_is_pinned"),
        ([_event("10:00", "11:00", "U10 turnering"), _event("11:00", "12:00", "U10 turnering")], (), "several_calendar_events_could_be_this_tournament"),
        ([_event("16:00", "18:00", "U10 turnering")], (), "calendar_lists_this_age_group_at_another_time_the_same_day"),
    ],
)
def test_unclear_cases_are_left_for_review(tmp_path, events, booking, reason) -> None:
    root = _write(tmp_path / "season", [])
    if booking is not None:
        _book(root, *booking)
    _publish(root, events)
    before = _facts(root)
    revision = _current_revision(root)

    result = _follow(root)

    assert result["adjusted"] == []
    assert [row["reason"] for row in result["review"]] == [reason]
    assert _facts(root) == before
    assert _current_revision(root) == revision


def test_calendar_replaces_an_earlier_stated_time(tmp_path) -> None:
    root = _write(tmp_path / "season", [])
    _book(root, "--stated-start", "10:00", "--stated-end", "12:00")
    _publish(root, [_event("10:30", "12:15", "U10 turnering")])

    assert len(_follow(root)["adjusted"]) == 1

    assert _facts(root) == ("10:30", "12:15", "confirmed_booked")
    records = CanonicalSeasonService(root=root).load(SEASON).decisions["manual_booking_assertions"]
    assert [record["status"] for record in records] == ["superseded"]


def test_plan_follows_an_adopted_event_that_the_club_moves_later(tmp_path) -> None:
    root = _write(tmp_path / "season", [_event("10:00", "11:45", "U10 turnering")])
    _follow(root)
    _publish(root, [_event("10:20", "12:10", "U10 turnering")])

    assert len(_follow(root)["adjusted"]) == 1

    assert _facts(root) == ("10:20", "12:10", "confirmed_booked")
    records = CanonicalSeasonService(root=root).load(SEASON).decisions["calendar_booking_associations"]
    assert sorted(record["status"] for record in records) == ["active", "superseded"]


def test_much_shorter_calendar_time_is_followed_and_flagged(tmp_path) -> None:
    root = _write(tmp_path / "season", [_event("10:00", "10:15", "U10 turnering")])

    result = _follow(root)

    assert [row["calendar"]["end"] for row in result["adjusted"]] == ["10:15"]
    assert result["adjusted"][0]["warnings"]


def test_untrusted_calendars_and_other_clubs_are_not_followed(tmp_path) -> None:
    event = _event("10:00", "11:45", "U10 turnering")
    untrusted = _write(tmp_path / "untrusted", [event], status="source_review_required")
    result = _follow(untrusted)
    assert (result["adjusted"], result["review"], result["untrusted_calendars"]) == ([], [], ["Alpha"])

    trusted = _write(tmp_path / "trusted", [event])
    assert _follow(trusted, club="Beta")["adjusted"] == []


def test_practice_events_and_indistinguishable_tournaments_are_never_adopted(tmp_path) -> None:
    practice = _write(tmp_path / "practice", [_event("10:00", "11:00", "U10 trening")])
    assert [row["reason"] for row in _follow(practice)["review"]] == ["another_calendar_event_overlaps"]

    second = _tournament("rvv-2", DAY, "14:00", "Alpha Arena", "Alpha")
    twins = _write(tmp_path / "twins", [_event("10:00", "11:45", "U10 turnering")], extra=(second,))
    assert _follow(twins)["adjusted"] == []


@pytest.mark.parametrize("extra", [[], [_event("10:00", "12:00", "U10 Serierunde")]])
def test_a_booking_listed_as_one_row_for_each_club_is_not_a_clash(tmp_path, capsys, extra) -> None:
    root = _write(tmp_path / "season", [])
    _book(root)
    rows = [_event("10:00", "12:00", "Jar"), _event("10:00", "12:00", "Jutul"), *extra]

    def conflicts() -> list[str]:
        capsys.readouterr()
        command = ["season", "normalize-placements", "--season", SEASON, "--root", str(root), "--dry-run", "--json"]
        assert main(command) == 0
        return [item["tournament_id"] for item in json.loads(capsys.readouterr().out)["conflicts"]]

    _publish(root, rows)
    result = _follow(root)
    assert (result["adjusted"], result["review"], conflicts()) == ([], [], [])

    _publish(root, [*rows, _event("11:30", "13:00", "U16")])
    assert conflicts() == [TID]


@pytest.mark.parametrize(("flags", "refused", "followed"), [((), False, 1), (("--dry-run",), False, 0), ((), True, 0)])
def test_refresh_makes_the_plan_follow_the_new_calendar(monkeypatch, capsys, flags, refused, followed) -> None:
    calls = []
    monkeypatch.setattr(
        "tournament_scheduler.application.canonical_season.store_facade.refresh_calendars",
        lambda **_: {"refused": refused, "verification_ok": True},
    )

    def follow(args):
        calls.append(args.club)
        return {"season": SEASON, "dry_run": False, "adjusted": [], "review": [], "untrusted_calendars": ["Beta"]}

    monkeypatch.setattr(calendar_management_command, "_follow_refreshed_calendar", follow)
    assert main(["season", "refresh-calendars", "--season", SEASON, "--club", "Alpha", *flags]) == 0
    assert calls == ["Alpha"] * followed
    assert ("calendar not trusted: Beta" in capsys.readouterr().out) == bool(followed)


def test_command_reports_the_change_as_text_and_json(tmp_path, capsys) -> None:
    root = _write(tmp_path / "season", [_event("10:00", "11:45", "U10 turnering")])
    command = ["season", "follow-calendar", "--season", SEASON, "--root", str(root), "--dry-run"]

    capsys.readouterr()
    assert main(command) == 0
    assert "10:00-12:00 becomes 10:00-11:45" in capsys.readouterr().out
    assert main([*command, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["adjusted"][0]["tournament_id"] == TID


def test_a_protected_start_time_follows_the_calendar_and_other_protections_hold(tmp_path) -> None:
    root = _write(tmp_path / "season", [])
    service = CanonicalSeasonService(root=root)
    snapshot = service.load(SEASON)
    fields = {"start_time": "10:00", "date": DAY}
    protections = build_move_protections(
        tournament_id=TID, changed_fields=fields, request_id="club:time", actor="tester", note="", created_at="t",
        source_revision="r",
    )
    service.store.write(snapshot.with_decisions({**snapshot.decisions, "change_protections": protections}))
    _publish(root, [_event("10:20", "12:10", "U10 turnering")])
    _seal(root)

    assert len(_follow(root)["adjusted"]) == 1

    decisions = service.load(SEASON).decisions
    active = {(item["field"], item["value"]) for item in active_change_protections(decisions)}
    assert active == {("start_time", "10:20"), ("date", DAY)}
    assert [item["value"] for item in decisions["change_protections"] if item["status"] == "released"] == ["10:00"]
