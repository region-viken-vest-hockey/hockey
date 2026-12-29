"""Forumbooking schedule scraper for Stage 2.

Forumbooking's public ``schema.aspx`` view renders one week of bookings as
plain HTML. The generic browser fallback only sees time ranges and therefore
collapses them onto the first day of each scraped month. This module parses the
Forumbooking-specific booking element ids and tooltip text so Jar Isforum events
keep their real dates, times, and customer labels.
"""

from __future__ import annotations

import html
import re
from datetime import date, datetime
from typing import Any

from bs4 import BeautifulSoup

from ..models import CalendarEvent
from ..utils.chromium import launch_chromium, open_page
from .date_coverage import delivered_days_coverage, iter_days
from .source_integrity import with_coverage

_HEADING_ID = "cphHuvud_lblRubrik"
_DATE_IN_ID_RE = re.compile(r"_(20\d{6})_\d+(?:\D|$)")
_TIME_RANGE_RE = re.compile(r"(\d{1,2}:\d{2})\s*-\s*(\d{1,2}:\d{2})")
_CUSTOMER_RE = re.compile(r"Customer:\s*([^<]+)", re.IGNORECASE)
_NOTE_RE = re.compile(r"Anmerkning:\s*([^<]+)", re.IGNORECASE)
_SCHEDULE_RANGE_RE = re.compile(r"(\d{2}\.\d{2}\.\d{4})\s*-\s*(\d{2}\.\d{2}\.\d{4})")


def _run_forumbooking_scraper(
    url: str,
    name: str,
    start_date: datetime,
    end_date: datetime,
) -> tuple[list[CalendarEvent], str]:
    """Scrape a Forumbooking weekly schedule by clicking next period.

    Returns ``(events, raw_html)``. A browser or navigation failure is raised,
    not returned as an empty result: Stage 2 reads a clean zero-event return as
    a genuinely empty calendar, so a failure must reach it as a scrape error.

    The events carry a coverage record. Forumbooking renders the week heading and
    its bookings in one server response, so a displayed week heading proves that
    week was delivered, bookings or not.
    """
    from playwright.sync_api import sync_playwright

    events: list[CalendarEvent] = []
    raw_html = ""
    delivered: set[date] = set()
    problems: dict[str, None] = {}
    start_ref = start_date.replace(hour=0, minute=0, second=0, microsecond=0)
    end_ref = end_date.replace(hour=23, minute=59, second=59, microsecond=0)
    max_weeks = max(1, ((end_ref.date() - start_ref.date()).days // 7) + 4)

    with sync_playwright() as p:
        browser = launch_chromium(p)
        try:
            page = open_page(browser, locale="nb-NO", viewport={"width": 375, "height": 900})
            page.goto(url, timeout=30_000, wait_until="domcontentloaded")
            page.wait_for_timeout(2_000)

            _forumbooking_navigate_to_week(page, start_ref)

            for _ in range(max_weeks):
                page.wait_for_timeout(800)
                page_content = page.content()
                raw_html += page_content

                week_start, _week_end = _parse_visible_week_range(page_content)
                week_days, week_problems = _delivered_week(page_content)
                delivered |= week_days
                problems.update(dict.fromkeys(week_problems))
                for event in _parse_forumbooking_schedule(page_content):
                    if start_ref <= event.datetime <= end_ref:
                        events.append(event)

                if week_start and week_start.date() > end_ref.date():
                    break
                if not _click_next_period(page):
                    break
        finally:
            browser.close()

    seen: set[tuple[str, str, str]] = set()
    unique: list[CalendarEvent] = []
    for event in events:
        key = (event.date, event.datetime.strftime("%H:%M"), event.name)
        if key not in seen:
            seen.add(key)
            unique.append(event)
    if not unique:
        problems["Forumbooking viste ingen bookinger i hele perioden."] = None
    coverage = delivered_days_coverage("Forumbooking", delivered, start_date, end_date, problems)
    return with_coverage(unique, **coverage), raw_html


def _delivered_week(page_content: str) -> tuple[set[date], list[str]]:
    """Return the days one page proves were delivered, and what it left unreadable."""
    soup = BeautifulSoup(page_content, "html.parser")
    week_start, week_end = _parse_visible_week_range(page_content)
    if soup.find(id=_HEADING_ID) is None or week_start is None or week_end is None:
        return set(), ["Forumbooking viste en side uten ukeoverskrift."]
    days = set(iter_days(week_start.date(), week_end.date()))
    week = f"{week_start:%Y-%m-%d}..{week_end:%Y-%m-%d}"
    problems: list[str] = []
    for div in _booking_elements(soup):
        event = _read_booking(div)
        if event is None:
            # An unreadable booking may occupy ice, so the week cannot prove a free slot.
            if div.get_text(strip=True) or div.get("onmouseover") or div.get("onfocus"):
                problems.append(f"Forumbooking-uken {week} har en booking uten lesbar dato eller tid.")
        elif event.datetime.date() not in days:
            problems.append(f"Forumbooking-uken {week} viste en booking fra {event.date}.")
    return days, problems


def _forumbooking_navigate_to_week(page: Any, target: datetime) -> None:
    """Click prev/next until the visible Forumbooking week contains target."""
    for _ in range(80):
        week_start, week_end = _parse_visible_week_range(page.content())
        if not week_start or not week_end:
            return
        target_day = target.date()
        if week_start.date() <= target_day <= week_end.date():
            return
        clicked = _click_previous_period(page) if target_day < week_start.date() else _click_next_period(page)
        if not clicked:
            return


def _click_next_period(page: Any) -> bool:
    return _click_period_button(page, "#lbnNext")


def _click_previous_period(page: Any) -> bool:
    return _click_period_button(page, "#lbnPrev")


def _click_period_button(page: Any, selector: str) -> bool:
    try:
        button = page.locator(selector).first
        if button.count() == 0:
            return False
        button.click(force=True)
        page.wait_for_timeout(1_500)
        return True
    except Exception:
        return False


def _parse_visible_week_range(page_content: str) -> tuple[datetime | None, datetime | None]:
    soup = BeautifulSoup(page_content, "html.parser")
    heading = soup.find(id=_HEADING_ID)
    text = heading.get_text(" ", strip=True) if heading else soup.get_text(" ", strip=True)[:200]
    match = _SCHEDULE_RANGE_RE.search(text)
    if not match:
        return None, None
    try:
        return (
            datetime.strptime(match.group(1), "%d.%m.%Y"),
            datetime.strptime(match.group(2), "%d.%m.%Y"),
        )
    except ValueError:
        return None, None


def _booking_elements(soup: BeautifulSoup) -> list[Any]:
    return soup.find_all("div", class_="bokning")


def _parse_forumbooking_schedule(page_content: str) -> list[CalendarEvent]:
    """Parse bookings from one Forumbooking schedule HTML page."""
    elements = _booking_elements(BeautifulSoup(page_content, "html.parser"))
    return [event for div in elements if (event := _read_booking(div)) is not None]


def _read_booking(div: Any) -> CalendarEvent | None:
    """Read one booking element, or ``None`` when its date or time is unreadable."""
    date_match = _DATE_IN_ID_RE.search(str(div.get("id", "")))
    tooltip = " ".join(str(div.get(attr, "")) for attr in ("onmouseover", "onfocus") if div.get(attr))
    tooltip = html.unescape(html.unescape(tooltip))
    search_text = f"{tooltip} {div.get_text(' ', strip=True)}"
    time_match = _TIME_RANGE_RE.search(search_text)
    if not date_match or not time_match:
        return None

    try:
        day = datetime.strptime(date_match.group(1), "%Y%m%d")
        start_hour, start_minute = (int(part) for part in time_match.group(1).split(":"))
        end_hour, end_minute = (int(part) for part in time_match.group(2).split(":"))
        event_dt = day.replace(hour=start_hour, minute=start_minute)
    except ValueError:
        return None

    duration = (end_hour + end_minute / 60.0) - (start_hour + start_minute / 60.0)
    if duration < 0:
        duration += 24

    customer_match = _CUSTOMER_RE.search(search_text)
    note_match = _NOTE_RE.search(search_text)
    customer = customer_match.group(1).strip() if customer_match else "Booking"
    note = note_match.group(1).strip() if note_match else ""
    return CalendarEvent(
        date=day.strftime("%d.%m.%Y"),
        name=f"{customer} - {note}" if note else customer,
        datetime=event_dt,
        duration_hours=duration,
    )
