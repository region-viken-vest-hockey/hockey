"""Booking status stays quick on a full season: work grows with relevant events only."""

from __future__ import annotations

from tournament_scheduler.booking import (
    assessment_candidates, booking_status_report as status_report, calendar_evidence, interval_facts,
)

TOURNAMENT = {"id": "t1", "date": "2026-10-10", "start_time": "10:00", "age_group": "U10",
              "host_club": "Skien", "arena": "Skien ishall"}
PROBLEM = {
    "ice_time_minutes": {"U10": 120},
    "club_busy_intervals": {
        "Skien": [{"date": f"2026-11-{day:02d}", "start": "10:00", "end": "12:00", "calendar_event": "Trening"}
                  for day in range(1, 29)],
        "Jar": [{"date": "2026-10-10", "start": "10:00", "end": "12:00", "calendar_event": "Kamp"}],
    },
}


def test_events_on_other_dates_do_not_derive_the_tournament_interval(monkeypatch):
    def refuse(*_args):
        raise AssertionError("the occupied interval is only needed on the tournament's own date")

    monkeypatch.setattr(interval_facts, "tournament_occupancy_interval_facts", refuse)
    monkeypatch.setattr(assessment_candidates, "tournament_occupancy_interval_facts", refuse)
    for event in calendar_evidence.iter_events(PROBLEM):
        if event["club"] == "Skien":
            candidate = assessment_candidates.assessment_candidate(
                TOURNAMENT, event, problem=PROBLEM, date_window_days=14)
            assert candidate is not None and candidate["covers_current_interval"] is False


def test_a_club_fingerprint_needs_no_fingerprint_per_event(monkeypatch):
    expected = calendar_evidence.club_calendar_fingerprint(PROBLEM, "Skien")
    monkeypatch.setattr(calendar_evidence, "event_fingerprint", None)
    assert calendar_evidence.club_calendar_fingerprint(PROBLEM, "Skien") == expected


def test_one_host_clubs_status_is_assessed_alone_and_equals_its_part_of_the_season(monkeypatch):
    other = {**TOURNAMENT, "id": "t2", "host_club": "Jar", "arena": "Jarhallen"}
    plan = {"tournaments": [TOURNAMENT, other]}
    decisions = {"schedule_fingerprint": "f", "tournaments": {}}
    whole = {row["tournament_id"]: row for row in status_report.booking_status_report(
        plan=plan, decisions=decisions, problem=PROBLEM)["tournaments"]}

    assessed = []
    original = status_report.booking_assessment

    def record(**kwargs):
        assessed.append(kwargs["clubs"])
        return original(**kwargs)

    monkeypatch.setattr(status_report, "booking_assessment", record)
    report = status_report.booking_status_report(
        plan=plan, decisions=decisions, problem=PROBLEM, host_club="skien ")
    assert assessed == [{"Skien"}]
    assert report["tournaments"] == [whole["t1"]]
