"""Deterministic source-integrity verdict (fail closed for negative claims).

A successful Stage 2 scrape is not automatically trustworthy evidence for the
conclusion that a tournament is *not* booked. These tests pin the reusable
verdict and the calendar-status downgrade it drives.
"""

from __future__ import annotations

import sys
import types
from datetime import date, datetime, timedelta

import pytest

from tournament_scheduler.pipeline.source_integrity import (
    INTEGRITY_COMPLETE,
    INTEGRITY_FAILED,
    INTEGRITY_PARTIAL,
    INTEGRITY_SUSPICIOUS,
    club_coverage_proven,
    downgrade_calendar_status_for_integrity,
    evaluate_source_integrity,
    integrity_by_source,
    with_coverage,
)


def _event(day: int, *, hour: int = 10, name: str = "Miniputt", location: str = "") -> dict:
    return {
        "date": f"{day:02d}.09.2026",
        "datetime": f"2026-09-{day:02d}T{hour:02d}:00:00",
        "name": name,
        "duration_hours": 2.0,
        "location": location,
    }


def _ok_events(count: int = 5) -> list[dict]:
    return [_event(day, name=f"Miniputt U10 #{day}") for day in range(1, count + 1)]


def test_clean_ical_source_is_complete_and_coverage_proven():
    source = {"name": "Ringerike", "type": "ical", "events": _ok_events(), "event_count": 5}

    integrity = evaluate_source_integrity(source, requested_start="2026-09-01", requested_end="2026-09-30")

    assert integrity["status"] == INTEGRITY_COMPLETE
    assert integrity["coverage_proven"] is True
    assert integrity["trusted_for_negative_claim"] is True
    assert integrity["reasons"] == []


def test_browser_navigation_source_without_proof_is_not_coverage_proven():
    # A week-navigating browser source that reports no coverage is not proven
    # even though it returned a clean event set.
    source = {"name": "Jar", "type": "forumbooking", "events": _ok_events(), "event_count": 5}

    integrity = evaluate_source_integrity(source)

    assert integrity["status"] == INTEGRITY_COMPLETE
    assert integrity["coverage_proven"] is False
    assert integrity["trusted_for_negative_claim"] is False


def test_blocked_and_skipped_sources_fail_closed():
    blocked = evaluate_source_integrity({"name": "Holmen", "type": "outlook", "blocked": True, "block_reason": "timeout"})
    skipped = evaluate_source_integrity({"name": "Holmen", "type": "outlook", "skipped": True, "skip_reason": "tom URL"})

    assert blocked["status"] == INTEGRITY_FAILED
    assert skipped["status"] == INTEGRITY_FAILED
    assert blocked["trusted_for_negative_claim"] is False
    assert skipped["trusted_for_negative_claim"] is False


def test_scraper_error_fails_closed_even_with_events():
    source = {
        "name": "Skien",
        "type": "brp_exigo",
        "events": _ok_events(3),
        "event_count": 3,
        "scraper_error": "Playwright crash mid-navigation",
    }

    integrity = evaluate_source_integrity(source)

    assert integrity["status"] == INTEGRITY_FAILED
    assert integrity["exceptions"] == ["Playwright crash mid-navigation"]


def test_suspicious_event_expectation_fails_closed():
    source = {
        "name": "Kongsberg",
        "type": "outlook",
        "events": _ok_events(2),
        "event_count": 2,
        "event_expectation": {"status": "low", "message": "for få hendelser"},
    }

    integrity = evaluate_source_integrity(source)

    assert integrity["status"] == INTEGRITY_SUSPICIOUS
    assert "for få hendelser" in integrity["reasons"]


def test_duplicate_heavy_source_fails_closed():
    events = [_event(day, name="Booket") for day in range(1, 6)] * 2
    source = {"name": "Tønsberg", "type": "bookup", "events": events, "event_count": len(events)}

    integrity = evaluate_source_integrity(source)

    assert integrity["status"] == INTEGRITY_SUSPICIOUS
    assert any("duplikater" in reason for reason in integrity["reasons"])


def test_event_count_regression_versus_previous_scrape_is_suspicious():
    source = {"name": "Tønsberg", "type": "bookup", "events": _ok_events(5), "event_count": 5}

    integrity = evaluate_source_integrity(source, previous_event_count=671)

    assert integrity["status"] == INTEGRITY_SUSPICIOUS
    assert any("671" in reason and "5" in reason for reason in integrity["reasons"])


def test_small_event_count_change_is_not_flagged():
    source = {"name": "Tønsberg", "type": "bookup", "events": _ok_events(9), "event_count": 9}

    integrity = evaluate_source_integrity(source, previous_event_count=10)

    assert integrity["status"] == INTEGRITY_COMPLETE


def test_explicit_partial_coverage_fails_closed():
    source = {
        "name": "Jar",
        "type": "forumbooking",
        "events": _ok_events(3),
        "event_count": 3,
        "coverage": {"status": INTEGRITY_PARTIAL, "navigation_complete": False, "exceptions": ["uke 12 mangler"]},
    }

    integrity = evaluate_source_integrity(source)

    assert integrity["status"] == INTEGRITY_PARTIAL
    assert integrity["navigation_complete"] is False
    assert integrity["exceptions"] == ["uke 12 mangler"]
    assert integrity["trusted_for_negative_claim"] is False


def test_coverage_annotated_events_carry_the_proof():
    events = with_coverage(_ok_events(3), status=INTEGRITY_COMPLETE, navigation_complete=True, exceptions=[])
    source = {"name": "Sandefjord Penguins", "type": "bookup", "events": events, "event_count": 3}

    integrity = evaluate_source_integrity(source)

    assert integrity["status"] == INTEGRITY_COMPLETE
    assert integrity["coverage_proven"] is True


def test_mismatched_coverage_requested_window_fails_closed():
    events = with_coverage(
        _ok_events(3),
        status=INTEGRITY_COMPLETE,
        navigation_complete=True,
        requested_start="2027-03-01",
        requested_end="2027-03-06",
        observed_start="2027-03-01",
        observed_end="2027-03-06",
        exceptions=[],
    )
    source = {"name": "Kongsberg", "type": "outlook", "events": events, "event_count": 3}

    integrity = evaluate_source_integrity(
        source,
        requested_start="2027-03-01",
        requested_end="2027-03-28",
    )

    assert integrity["status"] == INTEGRITY_PARTIAL
    assert integrity["coverage_proven"] is False
    assert any("annen sluttdato" in reason for reason in integrity["reasons"])


def test_reported_observed_window_shortfall_fails_closed():
    events = with_coverage(
        _ok_events(3),
        status=INTEGRITY_COMPLETE,
        navigation_complete=True,
        requested_start="2027-03-01",
        requested_end="2027-03-28",
        observed_start="2027-03-01",
        observed_end="2027-03-06",
        exceptions=[],
    )
    source = {"name": "Kongsberg", "type": "outlook", "events": events, "event_count": 3}

    integrity = evaluate_source_integrity(
        source,
        requested_start="2027-03-01",
        requested_end="2027-03-28",
    )

    assert integrity["status"] == INTEGRITY_PARTIAL
    assert integrity["coverage_proven"] is False
    assert integrity["trusted_for_negative_claim"] is False
    assert integrity["observed_end"] == "2027-03-06"
    assert any("22 dag" in reason for reason in integrity["reasons"])


def test_outlook_coverage_record_reports_missing_requested_months():
    from tournament_scheduler.pipeline.scraper_outlook import _outlook_coverage_record

    observed = []
    current = date(2027, 1, 15)
    while current <= date(2027, 2, 28):
        observed.append(current)
        current += timedelta(days=1)
    coverage = _outlook_coverage_record(
        observed,
        datetime(2027, 1, 15),
        datetime(2027, 3, 28),
        [],
    )

    assert coverage["status"] == INTEGRITY_PARTIAL
    assert coverage["navigation_complete"] is False
    assert coverage["requested_end"] == "2027-03-28"
    assert coverage["observed_end"] is None
    assert coverage["event_observed_end"] == "2027-02-28"
    assert any("2027-03-01" in reason for reason in coverage["exceptions"])


def test_outlook_coverage_record_requires_requested_days_not_just_month_heading():
    from tournament_scheduler.pipeline.scraper_outlook import _outlook_coverage_record

    observed = []
    current = date(2027, 3, 1)
    while current <= date(2027, 3, 6):
        observed.append(current)
        current += timedelta(days=1)

    coverage = _outlook_coverage_record(
        observed,
        datetime(2027, 3, 1),
        datetime(2027, 3, 28),
        [],
    )

    assert coverage["status"] == INTEGRITY_PARTIAL
    assert coverage["observed_end"] is None
    assert coverage["event_observed_end"] == "2027-03-06"
    assert any("22 dato" in reason and "2027-03-07..2027-03-28" in reason for reason in coverage["exceptions"])


def test_outlook_coverage_record_proves_verified_months_without_event_on_last_day():
    from tournament_scheduler.pipeline.scraper_outlook import _outlook_coverage_record

    coverage = _outlook_coverage_record(
        [date(2027, 1, 5)],
        datetime(2027, 1, 1),
        datetime(2027, 3, 28),
        [],
        [date(2027, 1, 1), date(2027, 2, 1), date(2027, 3, 1)],
        completeness_proven=True,
    )

    assert coverage["status"] == "complete"
    assert coverage["navigation_complete"] is True
    assert coverage["observed_start"] == "2027-01-01"
    assert coverage["observed_end"] == "2027-03-28"


def test_outlook_coverage_record_period_without_any_events_stays_partial():
    from tournament_scheduler.pipeline.scraper_outlook import _outlook_coverage_record

    coverage = _outlook_coverage_record(
        [], datetime(2027, 1, 1), datetime(2027, 1, 31), [], [date(2027, 1, 1)]
    )

    assert coverage["status"] == INTEGRITY_PARTIAL
    assert coverage["navigation_complete"] is False


def test_outlook_coverage_record_unverified_month_stays_partial():
    from tournament_scheduler.pipeline.scraper_outlook import _outlook_coverage_record

    coverage = _outlook_coverage_record(
        [date(2027, 1, 5)],
        datetime(2027, 1, 1),
        datetime(2027, 3, 28),
        [],
        [date(2027, 1, 1), date(2027, 3, 1)],
    )

    assert coverage["status"] == INTEGRITY_PARTIAL
    assert coverage["navigation_complete"] is False
    assert "2027-02-01..2027-02-28" in coverage["exceptions"][0]


def test_outlook_stable_verified_months_without_independent_proof_stay_partial():
    """Stable HTML plus one event per month (e.g. a truncated or partially
    loaded month) is not proof of complete loading: positive matching is kept,
    absence is not proven."""
    from tournament_scheduler.pipeline.scraper_outlook import _outlook_coverage_record

    coverage = _outlook_coverage_record(
        [date(2027, 1, 5), date(2027, 2, 5)],
        datetime(2027, 1, 1),
        datetime(2027, 2, 28),
        [],
        [date(2027, 1, 1), date(2027, 2, 1)],
    )

    assert coverage["status"] == INTEGRITY_PARTIAL
    assert coverage["navigation_complete"] is False
    assert coverage["event_observed_day_count"] == 2
    assert "ikke bevist" in coverage["exceptions"][0]

    with_error = _outlook_coverage_record(
        [], datetime(2027, 1, 1), datetime(2027, 1, 31), ["navigation failed"],
        [date(2027, 1, 1)],
    )
    assert with_error["navigation_complete"] is False


def test_outlook_iframe_records_only_rendered_dates(monkeypatch):
    from tournament_scheduler.pipeline.scraper_outlook import _run_outlook_scraper

    class _FakeNextButton:
        def click(self, *args, **kwargs):
            return None

    class _FakeFrame:
        def wait_for_timeout(self, *args, **kwargs):
            return None

        def content(self):
            days = "".join(
                f'<div aria-label="Practice, 10:00 AM to 11:00 AM, Monday, January {day}, 2027"></div>'
                for day in range(1, 32)
            )
            return f'<h2>January 2027</h2>{days}'

        def query_selector(self, selector):
            return _FakeNextButton()

    class _FakeIframe:
        def __init__(self):
            self.frame = _FakeFrame()

        def content_frame(self):
            return self.frame

    class _FakePage:
        def goto(self, *args, **kwargs):
            return None

        def wait_for_timeout(self, *args, **kwargs):
            return None

        def query_selector(self, selector):
            return _FakeIframe()

    class _FakeBrowser:
        def new_page(self, **_kwargs):
            return _FakePage()

        def close(self):
            return None

    class _FakeChromium:
        def launch(self, *args, **kwargs):
            return _FakeBrowser()

    class _FakePlaywright:
        chromium = _FakeChromium()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    sync_api = types.ModuleType("playwright.sync_api")
    sync_api.sync_playwright = lambda: _FakePlaywright()
    monkeypatch.setitem(sys.modules, "playwright", types.ModuleType("playwright"))
    monkeypatch.setitem(sys.modules, "playwright.sync_api", sync_api)

    events, _raw = _run_outlook_scraper(
        "https://example.com/outlook",
        "Kongsberg",
        datetime(2027, 1, 1),
        datetime(2027, 3, 28),
    )

    coverage = events.coverage
    assert coverage["status"] == INTEGRITY_PARTIAL
    assert coverage["observed_end"] is None
    assert coverage["event_observed_end"] == "2027-01-31"
    assert any("did not change" in reason for reason in coverage["exceptions"])


def test_outlook_displayed_month_reads_stable_next_control():
    from tournament_scheduler.pipeline.scraper_outlook import (
        _iframe_displayed_month,
        _month_start_from_label,
    )

    class _Button:
        def get_attribute(self, name):
            assert name == "aria-label"
            return "Go to next month \nOctober 2026"

    class _Frame:
        def query_selector(self, selector):
            assert "next month" in selector
            return _Button()

    assert _month_start_from_label("Go to next month \nOctober 2026", {"october": 10}) == date(2026, 10, 1)
    assert _month_start_from_label("no month here", {"october": 10}) is None
    assert _month_start_from_label(None, {"october": 10}) is None
    # The next-month control names the following month, so the displayed month is September.
    assert _iframe_displayed_month(_Frame(), {"october": 10}) == date(2026, 9, 1)


@pytest.mark.parametrize("unloaded_month", [None, 2])
def test_outlook_iframe_aligns_to_requested_start_month(monkeypatch, unloaded_month):
    from tournament_scheduler.pipeline.scraper_outlook import _run_outlook_scraper

    months = [
        date(2026, 12, 1),
        date(2027, 1, 1),
        date(2027, 2, 1),
        date(2027, 3, 1),
        date(2027, 4, 1),
        date(2027, 5, 1),
    ]
    state = {"index": 0}

    class _NavButton:
        def __init__(self, delta):
            self.delta = delta

        def get_attribute(self, name):
            assert name == "aria-label"
            target = months[min(max(state["index"] + self.delta, 0), len(months) - 1)]
            return f"Go to next month \n{target.strftime('%B %Y')}"

        def click(self):
            state["index"] = min(max(state["index"] + self.delta, 0), len(months) - 1)

    class _Frame:
        def wait_for_timeout(self, *args, **kwargs):
            return None

        def content(self):
            current = months[state["index"]]
            cells = "".join(
                f'<div aria-label="Practice, 10:00 AM to 11:00 AM, Monday, {current.strftime("%B")} {day}, {current.year}"></div>'
                for day in (1, 2, 3)
                if current.month != unloaded_month
            )
            return f'<h2>{current.strftime("%B %Y")}</h2>{cells}'

        def query_selector(self, selector):
            if "next month" in selector:
                return _NavButton(1)
            if "previous month" in selector:
                return _NavButton(-1)
            return None

    class _Iframe:
        def content_frame(self):
            return _Frame()

    class _Page:
        def goto(self, *args, **kwargs):
            return None

        def wait_for_timeout(self, *args, **kwargs):
            return None

        def query_selector(self, selector):
            return _Iframe()

    class _Browser:
        def new_page(self, **_kwargs):
            return _Page()

        def close(self):
            return None

    class _Chromium:
        def launch(self, *args, **kwargs):
            return _Browser()

    class _Playwright:
        chromium = _Chromium()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    sync_api = types.ModuleType("playwright.sync_api")
    sync_api.sync_playwright = lambda: _Playwright()
    monkeypatch.setitem(sys.modules, "playwright", types.ModuleType("playwright"))
    monkeypatch.setitem(sys.modules, "playwright.sync_api", sync_api)

    events, _raw = _run_outlook_scraper(
        "https://example.com/outlook",
        "Kongsberg",
        datetime(2027, 1, 1),
        datetime(2027, 3, 28),
    )

    scraped_months = {event.datetime.strftime("%Y-%m") for event in events}
    # The calendar opened on December 2026; scraping must align to January and
    # stop at March rather than silently covering December..February.
    if unloaded_month is not None:
        # A stable but unloaded February must not be masked by healthy months.
        assert scraped_months == {"2027-01", "2027-03"}
        assert events.coverage["status"] == "partial"
        assert events.coverage["navigation_complete"] is False
        assert any("2027-02-01..2027-02-28" in e for e in events.coverage["exceptions"])
        return
    assert scraped_months == {"2027-01", "2027-02", "2027-03"}
    assert events.coverage["event_observed_end"] == "2027-03-03"
    # Every month was navigated, stable and non-empty, but with no source-specific
    # load proof the scraper must not claim complete coverage.
    assert events.coverage["status"] == "partial"
    assert events.coverage["navigation_complete"] is False
    assert "ikke bevist" in events.coverage["exceptions"][0]


def test_outlook_dedup_keeps_distinct_same_name_same_day_bookings():
    from tournament_scheduler.models import CalendarEvent
    from tournament_scheduler.pipeline.scraper_outlook import _deduplicate_outlook_events

    events = [
        CalendarEvent(date="01.11.2026", name="Drammen Ballklubb", datetime=datetime(2026, 11, 1, 9, 0), duration_hours=1.0),
        # Same day and title, different booked interval: a distinct booking, not a DOM fragment.
        CalendarEvent(date="01.11.2026", name="Drammen Ballklubb", datetime=datetime(2026, 11, 1, 17, 0), duration_hours=1.0),
        # Exact repeated DOM fragment for the first booking must still collapse.
        CalendarEvent(date="01.11.2026", name="Drammen Ballklubb", datetime=datetime(2026, 11, 1, 9, 0), duration_hours=1.0),
    ]

    unique = _deduplicate_outlook_events(events)

    assert [(ev.datetime.hour, ev.duration_hours) for ev in unique] == [(9, 1.0), (17, 1.0)]


def test_outlook_dedup_keeps_same_hour_but_different_length_bookings():
    from tournament_scheduler.models import CalendarEvent
    from tournament_scheduler.pipeline.scraper_outlook import _deduplicate_outlook_events

    events = [
        CalendarEvent(date="21.11.2026", name="Åpen Ishall", datetime=datetime(2026, 11, 21, 12, 30), duration_hours=1.5),
        CalendarEvent(date="21.11.2026", name="Åpen Ishall", datetime=datetime(2026, 11, 21, 12, 30), duration_hours=2.0),
    ]

    unique = _deduplicate_outlook_events(events)

    assert sorted(ev.duration_hours for ev in unique) == [1.5, 2.0]


def test_downgrade_marks_known_club_as_source_review_required():
    sources = [{"name": "Jar", "type": "forumbooking", "events": _ok_events(2), "event_count": 2,
                "event_expectation": {"status": "suspicious", "message": "mistanke"}}]
    integrity = integrity_by_source(sources)

    status = downgrade_calendar_status_for_integrity(
        {"Jar": "known", "Holmen": "known"}, sources, integrity
    )

    assert status["Jar"] == "source_review_required"
    assert status["Holmen"] == "known"


def test_downgrade_preserves_operator_confirmed_and_fixed_allocation():
    sources = [
        {"name": "Jar", "type": "forumbooking", "events": _ok_events(2), "event_count": 2,
         "event_expectation": {"status": "low", "message": "lite"}},
        {"name": "Sandefjord Penguins", "type": "fixed_allocation", "events": [], "event_count": 0,
         "event_expectation": {"status": "low", "message": "lite"}},
    ]
    integrity = integrity_by_source(sources)

    status = downgrade_calendar_status_for_integrity(
        {"Jar": "known", "Sandefjord Penguins": "known"},
        sources,
        integrity,
        operator_confirmed=["Jar"],
    )

    assert status["Jar"] == "known"
    assert status["Sandefjord Penguins"] == "known"


def test_downgrade_does_not_promote_unknown_or_untrusted():
    sources = [{"name": "Tønsberg", "type": "bookup", "events": [], "event_count": 0,
                "event_expectation": {"status": "low", "message": "lite"}}]
    integrity = integrity_by_source(sources)

    status = downgrade_calendar_status_for_integrity({"Tønsberg": "untrusted"}, sources, integrity)

    assert status["Tønsberg"] == "untrusted"


def test_club_coverage_proven_requires_every_source():
    sources = [
        {"name": "Ringerike", "type": "ical", "events": _ok_events(2), "event_count": 2},
        {"name": "Ringerike ishall", "type": "forumbooking", "events": _ok_events(2), "event_count": 2},
    ]
    integrity = integrity_by_source(sources)

    proven = club_coverage_proven(sources, integrity)

    assert proven["Ringerike"] is False


def test_club_integrity_status_reports_the_worst_sibling():
    from tournament_scheduler.pipeline.source_integrity import club_integrity_status

    sources = [
        {"name": "Holmen", "type": "ical", "events": _ok_events(2), "event_count": 2},
        {"name": "Holmen Sportello", "type": "outlook", "events": _ok_events(2), "event_count": 2,
         "coverage": {"status": INTEGRITY_PARTIAL, "navigation_complete": False, "exceptions": ["uke mangler"]}},
    ]
    integrity = integrity_by_source(sources)

    assert club_integrity_status(sources, integrity)["Holmen"] == INTEGRITY_PARTIAL


def test_downgrade_marks_unproven_browser_source_as_review_required():
    """P1: a clean browser source without coverage proof is not `known`."""
    sources = [{"name": "Jar", "type": "forumbooking", "events": _ok_events(3), "event_count": 3}]
    integrity = integrity_by_source(sources)
    assert integrity["Jar"]["status"] == INTEGRITY_COMPLETE
    assert integrity["Jar"]["coverage_proven"] is False

    status = downgrade_calendar_status_for_integrity({"Jar": "known"}, sources, integrity)

    assert status["Jar"] == "source_review_required"


def test_coverage_proven_ical_source_stays_known():
    sources = [{"name": "Frisk Asker", "type": "ical", "events": _ok_events(3), "event_count": 3}]
    integrity = integrity_by_source(sources)

    status = downgrade_calendar_status_for_integrity({"Frisk Asker": "known"}, sources, integrity)

    assert status["Frisk Asker"] == "known"


# ---------------------------------------------------------------------------
# fabricated_interval_signal -- the normalized-interval form of the
# fabricated-fallback fingerprint owned by the source-integrity layer.
# ---------------------------------------------------------------------------


def _interval(day: int, start: str, end: str, *, title: str = "Jutul U10") -> dict:
    return {
        "date": f"2026-09-{day:02d}",
        "start": start,
        "end": end,
        "availability": "fixed_busy",
        "calendar_event": title,
    }


def test_fabricated_interval_signal_flags_midnight_one_hour_monoculture():
    from tournament_scheduler.pipeline.source_integrity import fabricated_interval_signal

    intervals = [_interval(day, "00:00", "01:00") for day in range(1, 31)]

    signal = fabricated_interval_signal(intervals)

    assert signal is not None
    assert "identisk varighet" in signal


def test_fabricated_interval_signal_ignores_real_varied_times():
    from tournament_scheduler.pipeline.source_integrity import fabricated_interval_signal

    intervals = [
        _interval(day, f"{10 + (day % 8):02d}:00", f"{12 + (day % 8):02d}:00")
        for day in range(1, 31)
    ]

    assert fabricated_interval_signal(intervals) is None


def test_fabricated_interval_signal_ignores_all_day_blocks():
    """A uniform all-day block is genuine occupancy, not a fallback value."""
    from tournament_scheduler.pipeline.source_integrity import fabricated_interval_signal

    intervals = [_interval(day, "00:00", "24:00") for day in range(1, 31)]

    assert fabricated_interval_signal(intervals) is None


def test_fabricated_interval_signal_ignores_too_few_entries():
    from tournament_scheduler.pipeline.source_integrity import fabricated_interval_signal

    intervals = [_interval(day, "00:00", "01:00") for day in range(1, 6)]

    assert fabricated_interval_signal(intervals) is None


def test_fabricated_interval_signal_flags_when_fabricated_short_is_modal_among_all_day():
    """A real all-day minority must not hide a fabricated short monoculture."""
    from tournament_scheduler.pipeline.source_integrity import fabricated_interval_signal

    all_day = [_interval(day, "00:00", "24:00") for day in range(1, 3)]
    fabricated = [_interval(day, "00:00", "01:00") for day in range(3, 31)]

    signal = fabricated_interval_signal(all_day + fabricated)

    assert signal is not None


def test_fabricated_interval_signal_all_day_modal_with_minority_placeholder_is_not_flagged():
    """Established behavior: all-day blocks are genuine occupancy, so a calendar
    they dominate is not treated as a fabricated midnight monoculture. The
    fingerprint (like ``hardcoded_value_signal``) requires the suspect short
    duration to be near-universal across the whole set, not merely present."""
    from tournament_scheduler.pipeline.source_integrity import fabricated_interval_signal

    all_day = [_interval(day, "00:00", "24:00") for day in range(1, 21)]
    fabricated_minority = [_interval(day, "00:00", "01:00") for day in range(21, 31)]

    assert fabricated_interval_signal(all_day + fabricated_minority) is None


def test_fabricated_interval_signal_malformed_collection_fails_closed():
    from tournament_scheduler.pipeline.source_integrity import fabricated_interval_signal

    # A non-iterable, a bare string and a mapping are all structurally unusable
    # evidence, not "no fabrication found".
    assert fabricated_interval_signal(42) is not None
    assert fabricated_interval_signal("00:00-01:00") is not None
    assert fabricated_interval_signal({"start": "00:00"}) is not None


def test_fabricated_interval_signal_unparseable_entries_fail_closed():
    from tournament_scheduler.pipeline.source_integrity import fabricated_interval_signal

    intervals = [
        {"date": f"2026-09-{day:02d}", "start": None, "end": None}
        for day in range(1, 31)
    ]

    assert fabricated_interval_signal(intervals) is not None


def test_fabricated_interval_signal_ignores_non_mapping_rows():
    from tournament_scheduler.pipeline.source_integrity import fabricated_interval_signal

    intervals = ["nonsense", None] + [_interval(day, "10:00", "12:00") for day in range(1, 31)]

    assert fabricated_interval_signal(intervals) is None
