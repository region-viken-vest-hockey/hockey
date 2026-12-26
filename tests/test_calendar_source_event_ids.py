"""A booked calendar event is recognised by the calendar's own event id after the club edits it."""

from __future__ import annotations

from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest

from tests.test_calendar_agreement import _codes, _published
from tests.test_calendar_completeness_audit import AS_OF, _audit, _event, _tournament
from tests.test_follow_calendar import DAY, SEASON, _event as _row, _facts, _follow, _publish, _write
from tests.test_ical_scraper import SAMPLE_ICAL_FEED
from tests.test_refresh_calendar_evidence import _patch_refresh_inputs, _promote
from tests.test_scraper_sportello import _FakeSession
from tournament_scheduler.application.canonical_season.calendars.fingerprints import calendar_evidence_fingerprint
from tournament_scheduler.application.canonical_season.store_facade import (
    confirm_calendar_booking,
    load_decisions,
    load_schedule,
    refresh_calendars,
)
from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService
from tournament_scheduler.booking.calendar_agreement import calendar_agreement
from tournament_scheduler.booking.calendar_bookings import iter_events, new_association_record
from tournament_scheduler.booking.calendar_source_ids import edited_events, events_by_source_id
from tournament_scheduler.data_sources.ical_scraper import ICalScraper
from tournament_scheduler.models_calendar import CalendarEvent
from tournament_scheduler.pipeline.scraper_event_helpers import _events_to_dicts
from tournament_scheduler.pipeline.scraper_sportello import _run_sportello_scraper

ORIGINAL = _event("U10 Turnering")


def _with_id(event, source_id="ev-1"):
    return {**event, "source_event_id": source_id}


def _accepted(tournament, event):
    return new_association_record(
        event={**event, "club": tournament["host_club"]}, tournament=tournament, actor="t", note="", source_revision="r",
        problem={"ice_time_minutes": {"U10": 120}, "club_busy_intervals": {tournament["host_club"]: [event]}},
    )


def _records(root):
    return CanonicalSeasonService(root=root).load(SEASON).decisions["calendar_booking_associations"]


# --- the id itself -----------------------------------------------------------------------


def test_scrapers_keep_the_calendars_own_id_through_the_checkpoint():
    cache = MagicMock()
    cache.get.return_value = None
    response = MagicMock(status_code=200, content=SAMPLE_ICAL_FEED)
    with patch("tournament_scheduler.data_sources.ical_scraper.requests.get", return_value=response):
        ical = ICalScraper("https://example.test/a.ics", cache=cache).scrape_calendar(
            "", "A", datetime(2026, 1, 1), datetime(2027, 12, 31)
        )
    booking = {"id": 77, "displayName": "U10", "startTime": "2026-09-03T08:00:00Z", "endTime": "2026-09-03T09:30:00Z"}
    sportello, _ = _run_sportello_scraper(
        "https://kalender.sportello.no/booking/1", "Holmen", datetime(2026, 9, 1), datetime(2026, 9, 30),
        session=_FakeSession([{"data": {"publicBookings": [booking]}}]),
    )

    assert "event-1@example.com" in {event.source_event_id for event in ical}
    assert [event.source_event_id for event in sportello] == ["77"]
    (row,) = _events_to_dicts(list(sportello))
    assert CalendarEvent.from_source_dict(row).source_event_id == "77"


def test_the_id_changes_neither_equality_nor_any_calendar_fingerprint():
    when = datetime(2026, 9, 12, 10)
    assert CalendarEvent("12.09.2026", "U10", when) == CalendarEvent("12.09.2026", "U10", when, source_event_id="x")
    plain, named = ({"club_busy_intervals": {"A": [event]}} for event in (ORIGINAL, _with_id(ORIGINAL)))
    assert [e["fingerprint"] for e in iter_events(plain)] == [e["fingerprint"] for e in iter_events(named)]
    assert calendar_evidence_fingerprint(plain, None) == calendar_evidence_fingerprint(named, None)


def test_an_id_shared_by_several_events_is_never_used():
    repeated = [_with_id(ORIGINAL), _with_id(_event("U10 Turnering", day="2026-09-19"))]
    assert events_by_source_id(repeated) == {}
    tournament = _tournament("t1")
    record = _accepted(tournament, _with_id(ORIGINAL))
    events = list(iter_events({"club_busy_intervals": {tournament["host_club"]: [
        _with_id(_event("U10 Turnering", start="11:00")), _with_id(_event("U10 Turnering", day="2026-09-19")),
    ]}}))
    assert edited_events([record], events) == []
    (other_club,) = iter_events({"club_busy_intervals": {"Jar": [_with_id(_event("U10 Turnering", start="11:00"))]}})
    assert edited_events([record], [other_club]) == []


def test_refresh_gives_existing_bookings_the_id_without_touching_anything_else(tmp_path, monkeypatch):
    def scraped(**extra):
        return [{"date": "12.09.2026", "name": "U10 turnering", "datetime": "2026-09-12T10:00:00", "duration_hours": 2.0,
                 **extra}]

    root = _promote(tmp_path)
    _patch_refresh_inputs(monkeypatch, busy=True, events_override=scraped())
    refresh_calendars(season=SEASON, root=root, actor="tester")
    problem = load_schedule(SEASON, root=root)["verification_context"]["problem"]
    (event,) = iter_events(problem)
    confirm_calendar_booking(
        season=SEASON, root=root, event_fingerprint=event["fingerprint"], tournament_id="u10-a-20260912"
    )
    (before,) = load_decisions(SEASON, root=root)["calendar_booking_associations"]

    _patch_refresh_inputs(monkeypatch, busy=True, events_override=scraped(source_event_id="ev-1"))
    result = refresh_calendars(season=SEASON, root=root, actor="tester")

    decisions = load_decisions(SEASON, root=root)
    assert decisions["calendar_booking_associations"] == [{**before, "source_event_id": "ev-1"}]
    assert result["changed"] is False


# --- season and calendars compared ---------------------------------------------------------


def _compare(tournament, event):
    record = _accepted({**tournament, "cancelled": False}, _with_id(ORIGINAL))
    audit = _audit([tournament], [event], decisions={"calendar_booking_associations": [record]})
    report = calendar_agreement(
        events=audit["events"], sources=audit["sources"], tournaments=[tournament], booked_ids={"t1"},
        published=_published(_tournament("t1")), planned_ends={"t1": "12:00"}, as_of=AS_OF,
    )
    return report, audit["events"][0]["reason"]


@pytest.mark.parametrize(
    "event",
    [
        _event("U10 Turnering", start="10:10", end="12:10"),
        _event("Serierunde U10"),
    ],
)
def test_an_edited_event_that_still_names_the_tournament_agrees(event):
    report, reason = _compare(_tournament("t1"), _with_id(event))
    assert (_codes(report["in_calendar"]), report["mismatches"]) == ([("t1", "in_calendar")], [])
    assert reason == "accepted_event_edited_in_calendar"


@pytest.mark.parametrize(
    "event",
    [
        _event("U10 Turnering", day="2026-12-05"),  # outside the days that are searched for a moved event
        _event("Avlyst"),
        _event("U16 trening"),
    ],
)
def test_an_event_that_the_club_moved_or_reused_is_a_mismatch_for_its_tournament(event):
    report, reason = _compare(_tournament("t1"), _with_id(event))
    assert (_codes(report["mismatches"]), report["in_calendar"]) == ([("t1", "calendar_has_another_slot")], [])
    assert reason == "accepted_event_changed_in_calendar"


def test_ice_of_a_cancelled_tournament_is_found_after_the_club_moved_it():
    report, _ = _compare(_tournament("t1", cancelled=True), _with_id(_event("U10 Turnering", day="2026-12-05")))
    assert _codes(report["mismatches"]) == [("t1", "cancelled_but_in_calendar")]


# --- the plan follows ------------------------------------------------------------------------


def _booked_season(tmp_path):
    root = _write(tmp_path / "season", [_with_id(_row("10:00", "11:45", "U10 turnering"))])
    assert len(_follow(root)["adjusted"]) == 1
    assert [record["source_event_id"] for record in _records(root)] == ["ev-1"]
    return root


@pytest.mark.parametrize(
    ("start", "end", "title"),
    [
        ("16:00", "18:00", "U10 turnering"),  # does not overlap the planned time at all
        ("10:20", "12:10", "Serierunde U10"),  # new time and new title
        ("10:00", "11:45", "Serierunde U10"),  # new title only
    ],
)
def test_the_plan_follows_an_event_with_the_same_id(tmp_path, start, end, title):
    root = _booked_season(tmp_path)
    _publish(root, [_with_id(_row(start, end, title))])

    result = _follow(root)

    assert ([row["calendar"] for row in result["adjusted"]], result["review"]) == ([{"start": start, "end": end}], [])
    assert _facts(root) == (start, end, "confirmed_booked")
    assert sorted(record["status"] for record in _records(root)) == ["active", "superseded"]
    assert _follow(root)["adjusted"] == []


@pytest.mark.parametrize(
    ("event", "reason"),
    [
        ({**_row("10:00", "11:45", "U10 turnering"), "date": "2026-10-18"}, "club_moved_this_calendar_event_to_another_date"),
        (_row("10:00", "11:45", "Avlyst"), "club_renamed_this_calendar_event"),
        (_row("16:00", "17:00", "U16 kamp"), "club_renamed_this_calendar_event"),
    ],
)
def test_a_new_date_or_another_purpose_is_left_for_a_person(tmp_path, event, reason):
    root = _booked_season(tmp_path)
    _publish(root, [_with_id(event)])
    before = _records(root)

    result = _follow(root)

    assert (result["adjusted"], [row["reason"] for row in result["review"]]) == ([], [reason])
    assert result["review"][0]["calendar_events"][0]["date"] == event["date"]
    assert (_records(root), result["review"][0]["date"]) == (before, DAY)


def test_another_event_at_another_time_is_not_followed_without_the_id(tmp_path):
    root = _booked_season(tmp_path)
    _publish(root, [_with_id(_row("16:00", "18:00", "U10 turnering"), "ev-2")])
    result = _follow(root)
    assert result["adjusted"] == []
    assert [row["reason"] for row in result["review"]] == ["calendar_lists_this_age_group_at_another_time_the_same_day"]
