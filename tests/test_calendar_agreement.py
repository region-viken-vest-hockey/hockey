"""The season and the club calendars are compared in both directions, and a publish stops on a mismatch."""

from __future__ import annotations

import json
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from tests.test_calendar_completeness_audit import AS_OF, CLUB, _association, _event, _fingerprint, _tournament
from tests.test_calendar_completeness_audit import _audit as _completeness
from tests.test_publish_rerun_after_incomplete import workspace as workspace  # noqa: PLC0414 - pytest fixture
from tests.test_published_season_sealing import _effective_projection, _publication_export, _tournament as _full
from tests.test_published_season_sealing import _write_canonical
from tournament_scheduler.booking.calendar_agreement import calendar_agreement
from tournament_scheduler.cli.rvv_cli import main
from tournament_scheduler.pipeline.publish_calendar_gate import apply_publish_calendar_gate

SEASON = "2026-2027"


def _published(*tournaments):
    return {row["id"]: {"cancelled": False, **row} for row in tournaments}


def _agreement(tournaments, events, *, published=None, booked=(), as_of=AS_OF, cancelled_for_good=(), **source):
    audit = _completeness(tournaments, events, as_of=as_of, **source)
    return calendar_agreement(
        events=audit["events"], sources=audit["sources"], tournaments=tournaments,
        booked_ids=set(booked), published=published, as_of=as_of, cancelled_for_good=cancelled_for_good,
        planned_ends={row["id"]: f"{int(row['start_time'][:2]) + 2:02d}:00" for row in tournaments},
    )


def _codes(rows):
    return [(row["id"], row["code"]) for row in rows]


def test_every_upcoming_tournament_in_its_calendar_agrees():
    report = _agreement([_tournament("t1")], [_event("U10 Turnering")])
    assert (report["status"], report["mismatches"], report["unverified"]) == ("AGREES", [], [])
    (row,) = report["in_calendar"]
    assert (row["id"], row["code"], row["event"]["event_fingerprint"]) == (
        "t1", "in_calendar", _fingerprint(_event("U10 Turnering"))
    )


def test_published_tournament_missing_from_its_calendar_is_a_mismatch():
    row = _tournament("t1")
    report = _agreement([row], [_event("U18 - Comet")], published=_published(row), booked=["t1"])
    assert (report["status"], _codes(report["mismatches"])) == ("MISMATCH", [("t1", "tournament_not_in_calendar")])


def test_a_completely_read_calendar_reports_absence_even_when_coverage_is_not_proven():
    row = _tournament("t1")
    report = _agreement([row], [_event("U18 - Comet")], published=_published(row), proven=False,
                        status="source_review_required")
    assert _codes(report["mismatches"]) == [("t1", "tournament_not_in_calendar")]


@pytest.mark.parametrize(
    ("source", "code"),
    [
        ({"status": "untrusted"}, "calendar_not_usable"),
        ({"integrity": "partial"}, "calendar_not_read_completely"),
        ({"observed": ("2026-09-01", "2026-09-11")}, "calendar_not_read_for_that_day"),
    ],
)
def test_a_calendar_that_cannot_answer_is_unverified_and_never_agreement(source, code):
    row = _tournament("t1")
    report = _agreement([row], [_event("U18 - Comet")], published=_published(row), booked=["t1"], **source)
    assert (report["status"], report["mismatches"], _codes(report["unverified"])) == ("NOT_PROVEN", [], [("t1", code)])
    assert report["unverified"][0]["recorded_as_booked"] is True


def test_calendar_that_omits_tournaments_is_unverified():
    row = _tournament("t1", club="Sandefjord Penguins")
    report = _agreement([row], [_event("U18 - Comet")], published=_published(row), club="Sandefjord Penguins",
                        configured=("Sandefjord Penguins",))
    assert _codes(report["unverified"]) == [("t1", "calendar_does_not_list_tournaments")]


def test_cancelled_tournament_with_ice_in_the_calendar_is_a_mismatch():
    report = _agreement([_tournament("t1", cancelled=True)], [_event("U10 Turnering")], published=_published(_tournament("t1")))
    (row,) = report["mismatches"]
    assert (row["id"], row["code"], row["changes_published_season"]) == ("t1", "cancelled_but_in_calendar", True)


def test_a_tournament_cancelled_for_good_waits_for_the_club_and_does_not_stop_publishing():
    row, event = _tournament("t1", cancelled=True), _event("U10 Turnering")
    report = _agreement([row], [event], published=_published(_tournament("t1")), cancelled_for_good={"t1"})
    assert (report["status"], report["mismatches"]) == ("NOT_PROVEN", [])
    assert _codes(report["unverified"]) == [("t1", "cancelled_waiting_for_club_to_remove_it")]
    gone = _agreement([row], [_event("U18 - Comet", start="19:00", end="20:00")], published=_published(_tournament("t1")), cancelled_for_good={"t1"})
    assert (gone["mismatches"], gone["unverified"]) == ([], [])


def test_played_day_counts_only_when_the_season_changes_what_is_published():
    later, cancelled, event = date(2026, 10, 1), _tournament("t1", cancelled=True), _event("U10 Turnering")
    assert _agreement([cancelled], [event], published=_published(cancelled), as_of=later)["mismatches"] == []
    report = _agreement([cancelled], [event], published=_published(_tournament("t1")), as_of=later)
    assert _codes(report["mismatches"]) == [("t1", "cancelled_but_in_calendar")]


def test_new_cancellation_that_the_calendar_cannot_answer_is_unverified():
    report = _agreement([_tournament("t1", cancelled=True)], [_event("Booket", start="15:00", end="17:00")],
                        published=_published(_tournament("t1")), status="untrusted")
    assert _codes(report["unverified"]) == [("t1", "cancellation_cannot_be_checked")]


def test_tournament_that_left_the_season_is_a_mismatch():
    report = _agreement([], [_event("U18 - Comet")], published=_published(_tournament("gone")))
    assert ("gone", "published_tournament_missing_from_season") in _codes(report["mismatches"])


def test_calendar_tournament_without_a_season_tournament_is_a_mismatch():
    event = _event("U12 Turnering", start="14:00", end="15:40")
    report = _agreement([_tournament("t1")], [_event("U10 Turnering"), event])
    assert _codes(report["mismatches"]) == [(_fingerprint(event)[:12], "calendar_event_not_in_season")]


def test_tournament_on_another_day_in_the_calendar_is_one_mismatch():
    row = _tournament("t1")
    report = _agreement([row], [_event("U10 Turnering", day="2026-09-13")], published=_published(row), booked=["t1"])
    assert _codes(report["mismatches"]) == [("t1", "calendar_has_another_slot")]


@pytest.mark.parametrize(("start", "end"), [("11:00", "13:00"), ("11:55", "13:55"), ("10:00", "11:30")])
def test_an_event_at_another_time_the_same_day_is_a_mismatch(start, end):
    report = _agreement([_tournament("t1")], [_event("U10 Turnering", start=start, end=end)])
    assert (_codes(report["mismatches"]), report["in_calendar"]) == ([("t1", "calendar_has_another_slot")], [])


@pytest.mark.parametrize(("start", "end", "differs"), [("10:10", "12:10", True), ("09:30", "12:30", True), ("10:00", "12:00", False)])
def test_a_small_difference_or_a_longer_booking_agrees_and_is_shown(start, end, differs):
    report = _agreement([_tournament("t1")], [_event("U10 Turnering", start=start, end=end)])
    (row,) = report["in_calendar"]
    assert (report["mismatches"], row["time_differs"], row["planned_time"]) == ([], differs, {"start": "10:00", "end": "12:00"})


@pytest.mark.parametrize("title", ["Booket", "Holmen kamp", "Trening"])
def test_new_cancellation_whose_ice_has_another_title_is_shown(title):
    report = _agreement([_tournament("t1", cancelled=True)], [_event(title)], published=_published(_tournament("t1")))
    (row,) = report["unverified"]
    assert (row["code"], row["event"]["title"]) == ("cancelled_slot_has_another_event", title)


def test_new_cancellation_inside_a_merged_event_is_shown_but_a_neighbour_is_not():
    tournaments = [_tournament("t1", cancelled=True), _tournament("t2", age="U12", start="12:00")]
    published = _published(_tournament("t1"), tournaments[1])
    merged = _agreement(tournaments, [_event("Turnering", start="10:00", end="14:00")], published=published)
    assert ("t1", "cancelled_slot_has_another_event") in _codes(merged["unverified"])
    own = _agreement(tournaments, [_event("U12 Turnering", start="11:50", end="14:00")], published=published)
    assert _codes(own["unverified"]) == []


def test_a_second_event_that_claims_an_accounted_for_tournament_is_shown():
    first, second = _event("U10 Turnering"), _event("U10 Serierunde", start="10:30", end="12:30")
    accepted = _association(first, _tournament("t1"))
    report = _agreement([_tournament("t1")], [first, second], decisions={"calendar_booking_associations": [accepted]})
    assert _codes(report["in_calendar"]) == [("t1", "in_calendar")]
    assert _codes(report["unverified"]) == [(_fingerprint(second)[:12], "calendar_event_is_unclear")]


@pytest.mark.parametrize(
    ("start", "end", "code"),
    [("11:00", "13:00", "calendar_has_another_slot"), ("10:10", "12:00", "calendar_event_is_unclear")],
)
def test_an_accepted_booking_whose_event_moved_is_a_mismatch(start, end, code):
    accepted = _association(_event("U10 Turnering"), _tournament("t1"))
    report = _agreement([_tournament("t1")], [_event("U10 Turnering", start=start, end=end)],
                        decisions={"calendar_booking_associations": [accepted]})
    assert _codes([*report["mismatches"], *report["unverified"]]) == [("t1", code)]


@pytest.mark.parametrize("title", ["Holmen kamp", "Booket"])
def test_an_event_that_took_over_the_old_slot_does_not_hide_the_move(title):
    moved = _event("U10 Turnering", start="11:55", end="13:55")
    report = _agreement([_tournament("t1")], [moved, _event(title, end="11:55")])
    (row,) = report["mismatches"]
    assert (row["code"], row["event"]["start"], report["in_calendar"]) == ("calendar_has_another_slot", "11:55", [])


def test_only_a_new_unbooked_proposal_may_await_the_host():
    row, events = _tournament("t1"), [_event("U18 - Comet")]
    assert _codes(_agreement([row], events, published={})["unverified"]) == [("t1", "new_proposal_awaiting_host")]
    moved = _published(_tournament("t1", start="15:00"))
    assert _codes(_agreement([row], events, published=moved)["unverified"]) == [("t1", "new_proposal_awaiting_host")]
    # Once it is published it has to be in the calendar, and a booking claim is always checked.
    assert _codes(_agreement([row], events, published=_published(row))["mismatches"]) == [("t1", "tournament_not_in_calendar")]
    assert _codes(_agreement([row], events, published={}, booked=["t1"])["mismatches"]) == [
        ("t1", "tournament_not_in_calendar")
    ]


def test_every_upcoming_tournament_has_exactly_one_outcome():
    plan = [_tournament("t1"), _tournament("t2", age="U12", start="14:00"), _tournament("t3", club="Unknown"),
            _tournament("t4", cancelled=True), _tournament("t5", day="2026-08-29")]
    report = _agreement(plan, [_event("U10 Turnering")], published=_published(*plan))
    rows = [row["tournament_id"] for key in ("in_calendar", "mismatches", "unverified") for row in report[key]]
    assert (sorted(rows), report["upcoming_tournament_count"]) == (["t1", "t2", "t3"], 3)


# --- the publish gate ----------------------------------------------------------------

UPCOMING = (date.today() + timedelta(days=30)).isoformat()


def _season(space, *, title):
    """A one-tournament season whose club calendar has one two-hour event titled *title*."""

    event = _event(title, day=UPCOMING)
    window = [(date.today() + timedelta(days=offset)).isoformat() for offset in (-30, 200)]
    problem = {
        "start_date": window[0], "end_date": window[1], "ice_time_minutes": {"U10": 120, "U12": 100},
        "club_calendar_status": {CLUB: "known"}, "club_busy_intervals": {CLUB: [event]},
        "club_source_integrity": {CLUB: "complete"}, "club_coverage_proven": {CLUB: True},
        "club_source_integrity_details": {CLUB: {"observed_start": window[0], "observed_end": window[1]}},
    }
    _write_canonical(space.season_root, [_full("rvv-1", UPCOMING, "10:00", "Hall", CLUB)], problem=problem)
    space.export_dir = _publication_export(
        space.repo, space.season_root, "2026-09-28T0908", _effective_projection(space.season_root)
    )
    (space.export_dir / "season_plan.html").write_text("<h1>plan</h1>", encoding="utf-8")


def _values(result):
    return dict(line.split("=", 1) for line in result.evidence if "=" in line)


def test_publish_stops_on_a_mismatch_and_passes_only_when_it_is_named(workspace):
    _season(workspace, title="U12 Turnering")
    event_id = _fingerprint(_event("U12 Turnering", day=UPCOMING))[:12]

    stopped = workspace.publish()
    assert stopped.status == "blocked"
    assert any(event_id in problem and "ikke i sesongen" in problem for problem in stopped.problems)
    assert workspace.publish(accept_calendar_mismatches=["something-else"]).status == "blocked"
    assert workspace.publish(dry_run=True).status == "blocked"

    accepted = workspace.publish(accept_calendar_mismatches=[event_id])
    assert accepted.status == "ok", (accepted.summary, accepted.problems)
    assert _values(accepted)["calendar_mismatches_accepted"] == event_id
    assert any("Godkjent avvik" in problem for problem in accepted.problems)


def test_publish_reports_what_the_calendars_confirm_and_saves_the_report(workspace):
    _season(workspace, title="U10 Turnering")
    result = workspace.publish()
    assert result.status == "ok", (result.summary, result.problems)
    assert "Kalendersjekk: 1 av 1" in result.summary
    values = _values(result)
    assert (values["calendar_tournaments_found"], values["calendar_mismatches"]) == ("1/1", "")
    report = json.loads((workspace.work_dir / "calendar_agreement.json").read_text(encoding="utf-8"))
    assert [row["id"] for row in report["in_calendar"]] == ["rvv-1"]
    # The fixture has no scrape time, so the result must say that the calendars are not fresh.
    assert any("ikke lest nylig" in problem for problem in result.problems)


def test_publish_stops_when_the_comparison_cannot_run(workspace):
    result, _ = apply_publish_calendar_gate(
        work_dir=str(workspace.work_dir), repo_dir=str(workspace.repo), manifest={"canonical_season": "1999-2000"},
        accepted=(), bundle_result=SimpleNamespace(artifacts=[]), decorate=lambda item: item,
    )
    assert result.status == "blocked"


def test_command_reports_the_changes_since_the_last_publication(workspace, capsys, tmp_path):
    _season(workspace, title="U10 Turnering")
    assert workspace.publish().status == "ok"
    args = ["season", "calendar-agreement", "--season", SEASON, "--root", str(workspace.season_root)]

    assert main([*args, "--json"]) == 2  # no scrape time in the fixture
    report = json.loads(capsys.readouterr().out)
    assert set(report) == {
        "schema_version", "season", "canonical_state_revision", "as_of", "evidence_origin", "last_publication_id",
        "changes_since_publication", "status", "exit_code", "upcoming_tournament_count", "in_calendar_count",
        "in_calendar", "mismatches", "accepted_mismatches", "unverified", "clubs_not_fresh", "calendars_read",
    }
    assert report["changes_since_publication"]["changed"] == {}
    assert main(args) == 2
    assert "Upcoming tournaments found in their club calendar: 1 of 1" in capsys.readouterr().out
    assert main([*args[:-1], str(tmp_path / "missing"), "--json"]) == 2
    assert "error" in json.loads(capsys.readouterr().out)
