"""An LLM or a person judges the calendar events no rule can read; everything after that reuses the answer."""

from __future__ import annotations

import json
from datetime import date

import pytest

from tests.test_follow_calendar import DAY, SEASON, TID, _book, _event, _facts, _follow, _publish, _seal, _write
from tests.test_published_season_sealing import _current_revision, _tournament
from tournament_scheduler.application.canonical_season.calendars.agreement import season_calendar_agreement
from tournament_scheduler.application.canonical_season.calendars.event_verdicts import (
    calendar_questions,
    record_calendar_verdicts,
)
from tournament_scheduler.application.canonical_season.shared import _resolve_plan_problem
from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService
from tournament_scheduler.booking.calendar_bookings import iter_events
from tournament_scheduler.booking.calendar_event_verdicts import judged_same
from tournament_scheduler.cli.rvv_cli import main
from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError

AS_OF = date(2026, 9, 21)
# Overlaps the planned 10:00-12:00, but nothing in the title says which tournament it is.
VAGUE = _event("09:30", "11:20", "Knøttecup små")


def _service(root):
    return CanonicalSeasonService(root=root)


def _questions(root):
    return calendar_questions(_service(root), season=SEASON, as_of=AS_OF)


def _candidate(root, title):
    (case,) = _questions(root)["cases"]
    (event,) = [item for item in case["candidates"] if item["title"] == title]
    return event


def _answer(root, title, verdict="same_tournament", **overrides):
    event = _candidate(root, title)
    return {"tournament_id": TID, "event_fingerprint": event["event_fingerprint"], "basis": event["basis"],
            "verdict": verdict, "reason": "The only children's event that day", **overrides}


def _record(root, *verdicts, **kwargs):
    return record_calendar_verdicts(
        _service(root), season=SEASON, verdicts=verdicts, judged_by="claude-test", actor="tester", as_of=AS_OF, **kwargs
    )


def _agreement(root):
    return season_calendar_agreement(_service(root), season=SEASON, as_of=AS_OF)


def test_a_judged_event_sets_the_plan_time_and_is_never_asked_again(tmp_path):
    root = _write(tmp_path / "season", [VAGUE])
    _seal(root)
    assert _follow(root)["adjusted"] == []
    assert _questions(root)["open_count"] == 1

    result = _record(root, _answer(root, "Knøttecup små"))

    assert [row["calendar"] for row in result["followed_calendar"]["adjusted"]] == [{"start": "09:30", "end": "11:20"}]
    assert _facts(root) == ("09:30", "11:20", "confirmed_booked")
    assert (_questions(root)["cases"], _agreement(root)["mismatches"]) == ([], [])
    (stored,) = _service(root).load(SEASON).decisions["calendar_event_verdicts"]
    assert (stored["verdict"], stored["judged_by"]) == ("same_tournament", "claude-test")
    assert (stored["facts"]["event"]["start"], stored["facts"]["tournament"]["start"]) == ("09:30", "10:00")
    assert _follow(root)["adjusted"] == []


def test_a_verdict_replaces_an_earlier_booking_that_the_club_retitled_and_moved(tmp_path):
    root = _write(tmp_path / "season", [_event("10:00", "11:45", "U10 turnering")])
    _follow(root)
    _publish(root, [_event("13:00", "14:30", "Knøttecup små")])

    _record(root, _answer(root, "Knøttecup små"))

    assert _facts(root) == ("13:00", "14:30", "confirmed_booked")


def test_an_observed_event_can_be_judged_in_a_calendar_that_cannot_prove_free_ice(tmp_path):
    root = _write(tmp_path / "season", [VAGUE], status="source_review_required")
    snapshot = _service(root).load(SEASON)
    schedule = json.loads(json.dumps(snapshot.schedule))
    schedule["verification_context"]["problem"]["club_source_integrity"] = {"Alpha": "complete"}
    _service(root).store.write(snapshot.with_schedule(schedule))
    _record(root, _answer(root, "Knøttecup små"))
    assert _facts(root) == ("09:30", "11:20", "confirmed_booked")


def test_a_named_event_at_another_time_is_asked_about_where_the_plan_does_not_follow_by_itself(tmp_path):
    root = _write(tmp_path / "season", [_event("10:40", "12:20", "U10 turnering")], status="source_review_required")
    snapshot = _service(root).load(SEASON)
    schedule = json.loads(json.dumps(snapshot.schedule))
    schedule["verification_context"]["problem"]["club_source_integrity"] = {"Alpha": "complete"}
    _service(root).store.write(snapshot.with_schedule(schedule))
    assert _follow(root)["adjusted"] == []
    assert [row["code"] for row in _agreement(root)["mismatches"]] == ["calendar_has_another_slot"]

    _record(root, _answer(root, "U10 turnering"))

    assert (_facts(root), _agreement(root)["mismatches"]) == (("10:40", "12:20", "confirmed_booked"), [])


@pytest.mark.parametrize("verdict", ["different_event", "unsure"])
def test_any_other_verdict_is_remembered_and_changes_nothing(tmp_path, verdict):
    root = _write(tmp_path / "season", [VAGUE])
    facts, before = _facts(root), _agreement(root)

    result = _record(root, _answer(root, "Knøttecup små", verdict))

    assert (result["followed_calendar"]["adjusted"], _facts(root)) == ([], facts)
    after = _agreement(root)
    assert [after[key] for key in ("status", "mismatches", "unverified")] == [
        before[key] for key in ("status", "mismatches", "unverified")
    ]
    questions = _questions(root)
    assert (questions["open_count"], questions["cases"][0]["candidates"][0]["verdict"]["verdict"]) == (0, verdict)


def test_a_verdict_stops_counting_when_its_facts_change(tmp_path):
    root = _write(tmp_path / "season", [VAGUE])
    old = _answer(root, "Knøttecup små", "different_event")
    _record(root, old)
    _publish(root, [_event("10:15", "12:00", "Knøttecup små")])
    assert _questions(root)["open_count"] == 1
    with pytest.raises(SeasonStateError, match="not a current question"):
        _record(root, old)


def test_an_event_on_another_date_is_never_followed_by_a_verdict(tmp_path):
    root = _write(tmp_path / "season", [{**_event("10:00", "12:00", "U10 turnering"), "date": "2026-10-18"}])
    facts = _facts(root)
    result = _record(root, _answer(root, "U10 turnering"))
    assert [row["reason"] for row in result["followed_calendar"]["review"]] == [
        "club_moved_this_calendar_event_to_another_date"
    ]
    assert _facts(root) == facts
    assert [row["code"] for row in _agreement(root)["mismatches"]] == ["calendar_has_another_slot"]


def test_a_verdict_does_not_override_what_the_club_said(tmp_path):
    root = _write(tmp_path / "season", [])
    _book(root, "--pin", "--pin-reason", "agreed by phone")
    _publish(root, [VAGUE])
    result = _record(root, _answer(root, "Knøttecup små"))
    assert [row["reason"] for row in result["followed_calendar"]["review"]] == ["club_time_is_pinned"]


def test_other_age_groups_and_other_tournaments_events_are_never_asked_about(tmp_path):
    second = _tournament("rvv-2", DAY, "14:00", "Alpha Arena", "Alpha")
    second["age_group"] = "U12"
    root = _write(tmp_path / "season", [VAGUE, _event("08:00", "09:00", "U16 kamp")], extra=(second,))
    titles = {event["title"] for case in _questions(root)["cases"] for event in case["candidates"]}
    assert titles == {"Knøttecup små"}
    first = _answer_for(root, TID)
    with pytest.raises(SeasonStateError, match="once for each event"):
        _record(root, first, _answer_for(root, "rvv-2"))


def _answer_for(root, tournament_id):
    (case,) = [case for case in _questions(root)["cases"] if case["tournament"]["tournament_id"] == tournament_id]
    (event,) = case["candidates"]
    return {"tournament_id": tournament_id, "event_fingerprint": event["event_fingerprint"], "basis": event["basis"],
            "verdict": "same_tournament", "reason": "r"}


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"verdict": "probably"}, "must be one of"),
        ({"reason": " "}, "lacks reason"),
        ({"basis": "0" * 64}, "facts that have changed"),
        ({"event_fingerprint": "0" * 64}, "not a current question"),
    ],
)
def test_an_invalid_verdict_refuses_the_whole_set(tmp_path, overrides, message):
    root = _write(tmp_path / "season", [VAGUE])
    revision, good = _current_revision(root), _answer(root, "Knøttecup små", "unsure")
    with pytest.raises(SeasonStateError, match=message):
        _record(root, good, {**good, **overrides})
    assert _current_revision(root) == revision


def test_command_lists_the_cases_and_records_a_file_of_verdicts(tmp_path, capsys):
    root = _write(tmp_path / "season", [VAGUE])
    command = ["season", "judge-calendar-events", "--season", SEASON, "--root", str(root), "--as-of", AS_OF.isoformat()]
    capsys.readouterr()
    assert main([*command, "--json"]) == 0
    event = json.loads(capsys.readouterr().out)["cases"][0]["candidates"][0]
    path = tmp_path / "verdicts.json"
    path.write_text(json.dumps({"verdicts": [{
        "tournament_id": TID, "event_fingerprint": event["event_fingerprint"], "basis": event["basis"],
        "verdict": "same_tournament", "reason": "Same morning, same hall",
    }]}))
    revision = _current_revision(root)

    record = [*command, "--verdicts", str(path), "--judged-by", "claude-test"]
    assert main([*record, "--dry-run"]) == 0
    assert _current_revision(root) == revision
    assert main(record) == 0
    assert "10:00-12:00 becomes 09:30-11:20" in capsys.readouterr().out
    assert main(command) == 0
    assert "0 open case(s)" in capsys.readouterr().out


def _identified(event, source_id):
    return {**event, "source_event_id": source_id}


def test_when_the_calendar_id_shows_the_event_only_that_event_may_be_judged(tmp_path):
    root = _write(tmp_path / "season", [_identified(_event("10:00", "11:45", "U10 turnering"), "ours")])
    _follow(root)
    unrelated = _event("07:00", "09:00", "Booking")
    _publish(root, [_identified(unrelated, "other"), _identified(_event("10:20", "12:05", "Hall"), "ours")])

    (case,) = _questions(root)["cases"]

    assert [event["title"] for event in case["candidates"]] == ["Hall"]


def test_a_stored_verdict_never_outranks_the_calendar_id(tmp_path):
    root = _write(tmp_path / "season", [_event("10:00", "11:45", "U10 turnering")])
    _follow(root)
    _publish(root, [_event("07:00", "08:30", "Booking"), _event("16:00", "17:45", "Hall")])
    answer = _answer(root, "Booking")
    service = _service(root)
    snapshot = service.load(SEASON)
    (case,) = _questions(root)["cases"]
    service.store.write(snapshot.with_decisions({
        **snapshot.decisions, "calendar_event_verdicts": [{**answer, "judged_by": "x", "judged_at": "t"}],
        "calendar_booking_associations": [
            {**record, "source_event_id": "ours"} for record in snapshot.decisions["calendar_booking_associations"]
        ],
    }))
    assert case["tournament"]["tournament_id"] == TID
    _publish(root, [_event("07:00", "08:30", "Booking"), _identified(_event("16:00", "17:45", "Hall"), "ours")])

    result = _follow(root)

    assert (result["adjusted"], [row["reason"] for row in result["review"]]) == ([], ["club_renamed_this_calendar_event"])


def test_an_event_that_the_calendar_id_ties_to_another_tournament_is_not_offered(tmp_path):
    second = _tournament("rvv-2", "2026-10-18", "14:00", "Alpha Arena", "Alpha")
    accepted = {**_event("14:00", "16:00", "U10 turnering"), "date": "2026-10-18"}
    root = _write(tmp_path / "season", [_identified(accepted, "theirs")], extra=(second,))
    assert _follow(root)["review"] == []
    moved = _event("12:10", "13:50", "Booking")

    _publish(root, [_identified(moved, "other")])
    assert TID in {case["tournament"]["tournament_id"] for case in _questions(root)["cases"]}
    _publish(root, [_identified(moved, "theirs")])
    (case,) = _questions(root)["cases"]

    assert (case["tournament"]["tournament_id"], [event["title"] for event in case["candidates"]]) == ("rvv-2", ["Booking"])


def test_an_age_group_with_a_team_letter_is_read(tmp_path):
    root = _write(tmp_path / "season", [_event("10:20", "12:00", "U15A kamp"), _event("12:00", "13:30", "U10B lag")])
    (case,) = _questions(root)["cases"]
    assert [event["title"] for event in case["candidates"]] == ["U10B lag"]


def test_a_verdict_is_not_the_same_booking_after_the_tournament_changed(tmp_path):
    root = _write(tmp_path / "season", [VAGUE])
    _record(root, _answer(root, "Knøttecup små", "unsure"))
    snapshot = _service(root).load(SEASON)
    problem = _resolve_plan_problem(snapshot.schedule, None, snapshot.decisions)
    (event,) = iter_events(problem)
    tournament = snapshot.schedule["plan"]["tournaments"][0]
    (record,) = snapshot.decisions["calendar_event_verdicts"]
    decisions = {**snapshot.decisions, "calendar_event_verdicts": [{**record, "verdict": "same_tournament"}]}
    assert judged_same(decisions, tournament, event, problem)
    assert not judged_same(decisions, {**tournament, "start_time": "11:00"}, event, problem)
    assert not judged_same(decisions, {**tournament, "age_group": "U9"}, event, problem)
