"""Forumbooking (Jar) and Sportello (Holmen) prove which days they really delivered.

Only a source that delivered every requested day may support "this slot is free". The browser
and the API are replaced by fixed pages and answers; the integrity verdict is the real one.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

import pytest

from tournament_scheduler.pipeline import scraper_forumbooking as forumbooking
from tournament_scheduler.pipeline.scraper_sportello import _run_sportello_scraper
from tournament_scheduler.pipeline.source_integrity import evaluate_source_integrity

START, END = datetime(2026, 11, 2), datetime(2026, 11, 28)
SPORTELLO_URL = "https://kalender.sportello.no/booking/11055"


def _verdict(name: str, source_type: str, events: Any) -> dict[str, Any]:
    rows = [{"date": e.date, "datetime": e.datetime.isoformat(), "name": e.name} for e in events]
    source = {"name": name, "type": source_type, "events": rows, "event_count": len(rows), "coverage": events.coverage}
    return evaluate_source_integrity(
        source, requested_start=START.date().isoformat(), requested_end=END.date().isoformat()
    )


def _booking(day: date, text: str = "10:00-11:00") -> str:
    return f'<div id="cphHuvud_div_2_{day:%Y%m%d}_1" class="bokning">Jar Hockey {text}</div>'


def _week(monday: date, bookings: str = "") -> str:
    sunday = monday + timedelta(days=6)
    return f'<span id="cphHuvud_lblRubrik">Uke {monday:%d.%m.%Y} - {sunday:%d.%m.%Y}</span>{bookings}'


class _Page:
    """Shows one fixed page per week and moves with the next/previous buttons."""

    def __init__(self, pages: list[str]) -> None:
        self.pages, self.index = pages, 0

    def __getattr__(self, _name: str):
        return lambda *_args, **_kwargs: None

    def content(self) -> str:
        return self.pages[self.index]

    def step(self, offset: int) -> bool:
        if not 0 <= self.index + offset < len(self.pages):
            return False
        self.index += offset
        return True


def _scrape_jar(monkeypatch, pages: list[str]):
    import playwright.sync_api as sync_api

    page = _Page(pages)

    class _Playwright:
        chromium = property(lambda self: self)

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def launch(self, **_kwargs):
            return self

        def new_page(self, **_kwargs):
            return page

        def close(self):
            return None

    monkeypatch.setattr(sync_api, "sync_playwright", _Playwright)
    monkeypatch.setattr(forumbooking, "_click_next_period", lambda _page: page.step(1))
    monkeypatch.setattr(forumbooking, "_click_previous_period", lambda _page: page.step(-1))
    events, _raw = forumbooking._run_forumbooking_scraper("https://example.test", "Jar", START, END)
    return events


MONDAYS = [date(2026, 11, 2) + timedelta(weeks=n) for n in range(5)]


def test_forumbooking_proves_every_displayed_week_even_an_empty_one(monkeypatch) -> None:
    pages = [_week(monday, "" if n == 2 else _booking(monday)) for n, monday in enumerate(MONDAYS)]
    verdict = _verdict("Jar", "forumbooking", _scrape_jar(monkeypatch, pages))

    assert verdict["coverage_proven"] is True
    assert verdict["trusted_for_negative_claim"] is True
    # The last requested day has no booking of its own but was displayed.
    assert verdict["observed_end"] == "2026-11-28"


@pytest.mark.parametrize(
    ("pages", "reason"),
    [
        ([_week(m, _booking(m)) for m in MONDAYS[:2]], "2026-11-16..2026-11-28"),
        ([_week(m, _booking(m)) for m in (MONDAYS[0], MONDAYS[1], MONDAYS[3], MONDAYS[4])], "2026-11-16..2026-11-22"),
        ([_week(MONDAYS[0], _booking(MONDAYS[0])), "<p>Feil</p>", *[_week(m) for m in MONDAYS[2:]]], "uten ukeoverskrift"),
        ([_week(m, _booking(m, "hele dagen")) for m in MONDAYS], "uten lesbar dato eller tid"),
        ([_week(m, _booking(m + timedelta(days=7))) for m in MONDAYS], "viste en booking fra"),
        ([_week(m) for m in MONDAYS], "ingen bookinger"),
    ],
    ids=["stopped-early", "skipped-week", "broken-page", "unreadable-booking", "stale-grid", "no-bookings"],
)
def test_forumbooking_gap_or_unreadable_page_stays_partial(monkeypatch, pages: list[str], reason: str) -> None:
    verdict = _verdict("Jar", "forumbooking", _scrape_jar(monkeypatch, pages))

    assert verdict["status"] == "partial"
    assert verdict["coverage_proven"] is False
    assert verdict["trusted_for_negative_claim"] is False
    assert any(reason in item for item in verdict["reasons"])


class _Session:
    def __init__(self, answer: Any) -> None:
        self.answer = answer

    def post(self, *_args, **_kwargs):
        return self

    def raise_for_status(self) -> None:
        return None

    text = "{}"

    def json(self) -> Any:
        return self.answer


def _scrape_holmen(answer: Any):
    events, _raw = _run_sportello_scraper(SPORTELLO_URL, "Holmen", START, END, session=_Session(answer))
    return events


READABLE = {"id": 1, "displayName": "U10", "startTime": "2026-11-14T10:00:00Z", "endTime": "2026-11-14T12:00:00Z"}


def test_sportello_answer_proves_the_requested_window() -> None:
    verdict = _verdict("Holmen", "sportello", _scrape_holmen({"data": {"publicBookings": [READABLE]}}))

    assert verdict["coverage_proven"] is True
    assert verdict["trusted_for_negative_claim"] is True


@pytest.mark.parametrize("bookings", [[], [READABLE, {"id": 2, "displayName": "U9"}]], ids=["empty", "unreadable"])
def test_sportello_empty_or_unreadable_answer_stays_partial(bookings: list[dict[str, Any]]) -> None:
    verdict = _verdict("Holmen", "sportello", _scrape_holmen({"data": {"publicBookings": bookings}}))

    assert verdict["status"] == "partial"
    assert verdict["trusted_for_negative_claim"] is False


@pytest.mark.parametrize("answer", [{"data": None}, {"data": {"publicBookings": None}}, []])
def test_sportello_answer_without_a_booking_list_is_an_error(answer: Any) -> None:
    with pytest.raises(RuntimeError, match="manglet bookinglisten"):
        _scrape_holmen(answer)


@pytest.mark.parametrize(
    ("observed", "message"),
    [({"date": "2026-11-14"}, "Calendar event found"), (None, "not proof of absence")],
)
def test_booking_status_separates_a_found_event_from_proven_absence(observed: Any, message: str) -> None:
    from tournament_scheduler.application.canonical_season.calendars.status import _attention

    row = {"calendar_covers_window": False, "interval_comparison": {"observed": observed}}
    [only] = _attention(row, {"club_calendar_status": {"Jar": "known"}}, "Jar")
    assert message in only
