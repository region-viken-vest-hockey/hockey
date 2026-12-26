"""Per-club scraper strategies that describe how to navigate each calendar system.

Each :class:`ScraperStrategy` tells a browser-capable recovery harness how to
interact with a particular club's calendar site — what kind of page it is, what
navigation patterns to expect, and whether there's a simple deterministic
fallback (iframes, date params, iCal feed).

Strategies are organised by **calendar engine** since clubs using the same
platform family usually share navigation patterns or API shapes (for example,
Sportello's public GraphQL endpoint) even though their URLs differ.

A browser-capable harness:
  1. Looks up the strategy for the current source
  2. Launches the Python browser worker
  3. Uses its model to evaluate page content and decide the next action
  4. Uses the strategy hints to guide the LLM

A strategy never holds a URL: the operator owns those in ``input.xlsx``. Look one up
through ``source_capability.resolve_source_capability``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class CalendarEngine(str, Enum):
    """The booking/calendar platform a club's site uses."""

    OUTLOOK_IFRAME = "outlook_iframe"
    """Outlook Web Calendar rendered inside an iframe (Kongsberg)."""

    DATE_PARAM = "date_param"
    """Plain web page navigable via ?date=YYYY-MM-DD (Skien brp.exigo.no)."""

    TEAMUP_ICAL = "teamup_ical"
    """Teamup iCal feed — deterministic, no browser needed."""

    FORUMBOOKING = "forumbooking"
    """Forumbooking HTML schema viewer with JS month navigation (Jar)."""

    BOOKUP_SPA = "bookup_spa"
    """BookUp SPA with JS-rendered booking widget (Tønsberg)."""

    SPORTELLO = "sportello"
    """Sportello booking widget SPA (Holmen)."""

    STYLED_CALENDAR = "styled_calendar"
    """StyledCalendar JS widget (Jutul / Bærum ishall)."""

    GENERIC_ICAL = "generic_ical"
    """Any other deterministic iCal feed."""


@dataclass
class ScraperStrategy:
    """Config describing how to scrape a club's calendar.

    Attributes
    ----------
    engine:
        The calendar system type.
    has_iframe:
        Whether the calendar content lives inside an ``<iframe>``.
    date_param:
        The query parameter name for date navigation (e.g. ``"date"``).
        Empty string means no date parameter.
    month_selector:
        Playwright selector for the "next month" button.
    event_pattern:
        Hint for the LLM about what event data looks like (free text).
    direct_scraper:
        If true, the existing deterministic scraper can handle this source.
    initial_navigation:
        Optional list of actions to perform before scraping starts.
        Each action is a dict with ``cmd``, ``selector``, etc. A ``goto`` step
        opens the configured source URL.
    note:
        Free-text notes for the developer.
    """

    engine: CalendarEngine
    has_iframe: bool = False
    date_param: str = ""
    month_selector: str = 'button[aria-label*="next month"]'
    event_pattern: str = ""
    direct_scraper: bool = False
    initial_navigation: list[dict[str, Any]] = field(default_factory=list)
    credential_env_vars: list[str] = field(default_factory=list)
    note: str = ""


# ---------------------------------------------------------------------------
# Strategy definitions per club
# ---------------------------------------------------------------------------

STRATEGIES: dict[str, ScraperStrategy] = {
    "Kongsberg": ScraperStrategy(
        engine=CalendarEngine.OUTLOOK_IFRAME,
        has_iframe=True,
        month_selector='button[aria-label*="next month"]',
        event_pattern="Outlook Web Calendar aria-label attributes",
        direct_scraper=True,
        note="Works with existing iframe-based deterministic scraper.",
    ),
    "Kongsberg ballhall": ScraperStrategy(
        engine=CalendarEngine.OUTLOOK_IFRAME,
        has_iframe=True,
        month_selector='button[aria-label*="next month"]',
        event_pattern="Outlook Web Calendar aria-label attributes",
        direct_scraper=True,
        note="Works with existing iframe-based deterministic scraper.",
    ),
    "Skien": ScraperStrategy(
        engine=CalendarEngine.DATE_PARAM,
        date_param="date",
        month_selector="",
        event_pattern="BRP/Exigo Next.js page with embedded daily events JSON and ?date=YYYY-MM-DD navigation",
        direct_scraper=True,
        note="BRP/Exigo daily booking page. Scrape each day because the page does not expose a full month at once.",
    ),
    "Ringerike": ScraperStrategy(
        engine=CalendarEngine.TEAMUP_ICAL,
        direct_scraper=True,
        note="Deterministic iCal feed — already integrated.",
    ),
    "Tønsberg": ScraperStrategy(
        engine=CalendarEngine.BOOKUP_SPA,
        has_iframe=True,
        date_param="",
        month_selector=".fc-next-button",
        event_pattern="FullCalendar timeGrid fc-time-grid-event bookings in iframe, clicked for Leietaker/Formål detail",
        initial_navigation=[
            {"cmd": "goto", "wait_ms": 3000},
            {"cmd": "click", "selector": "text=Se tilgjengelighet", "wait_ms": 5000},
        ],
        credential_env_vars=[],
        direct_scraper=True,
        note="Bookup SPA — the public 'Se tilgjengelighet' view exposes full per-slot Leietaker/Formål detail with no login required.",
    ),
    # Sandefjord Penguins is intentionally absent here (issue #261): the club
    # has a known fixed weekend ice-time allocation instead of a bookable
    # BookUp calendar, so Stage 2 never needs to scrape or MFA-recover a
    # Sandefjord BookUp session. See `tournament_scheduler.booking.sandefjord_allocation`.
    "Jar": ScraperStrategy(
        engine=CalendarEngine.FORUMBOOKING,
        has_iframe=False,
        month_selector="#lbnNext",
        event_pattern="Forumbooking weekly schedule div.bokning elements with YYYYMMDD ids and tooltip time/customer text",
        direct_scraper=True,
        note="Forumbooking HTML schema viewer scraped directly week-by-week.",
    ),
    "Holmen": ScraperStrategy(
        engine=CalendarEngine.SPORTELLO,
        has_iframe=False,
        month_selector="",
        event_pattern="",
        direct_scraper=True,
        note="Sportello SPA booking widget. Public GraphQL API is scraped deterministically.",
    ),
    "Jutul": ScraperStrategy(
        engine=CalendarEngine.STYLED_CALENDAR,
        has_iframe=False,
        month_selector="",
        event_pattern="",
        note="StyledCalendar JS widget. Pi's model navigates the embedded calendar.",
    ),
    "Frisk Asker": ScraperStrategy(
        engine=CalendarEngine.TEAMUP_ICAL,
        direct_scraper=True,
        note="Deterministic iCal feed.",
    ),
}


def has_direct_scraper(strategy: ScraperStrategy) -> bool:
    """Whether this strategy can be handled by the existing deterministic scraper."""
    return strategy.direct_scraper


def requires_credentials(strategy: ScraperStrategy) -> bool:
    """Whether this strategy needs environment-variable credentials for scraping."""
    return len(strategy.credential_env_vars) > 0


def needs_llm_agent(strategy: ScraperStrategy) -> bool:
    """Whether this strategy requires a browser/LLM-assisted harness to scrape."""
    return not has_direct_scraper(strategy)


def get_deterministic_scraper_type(strategy: ScraperStrategy) -> str | None:
    """Return a string identifier for the direct (non-LLM) scraper type, or None.

    Maps ``strategy.engine`` to the scraper type string used by the pipeline
    dispatch layer:

    * ``STYLED_CALENDAR``          → ``"styledcalendar"``
    * ``BOOKUP_SPA``               → ``"bookup"``
    * ``OUTLOOK_IFRAME``           → ``"browser"``
    * ``DATE_PARAM``               → ``"brp_exigo"``
    * ``FORUMBOOKING``             → ``"forumbooking"``
    * ``SPORTELLO``                → ``"sportello"``
    * ``TEAMUP_ICAL``              → ``"ical"``
    * ``GENERIC_ICAL``             → ``"ical"``

    Returns ``None`` for engines that have no direct scraper (i.e. those that
    require the LLM agent).
    """
    _MAP: dict[CalendarEngine, str] = {
        CalendarEngine.STYLED_CALENDAR: "styledcalendar",
        CalendarEngine.BOOKUP_SPA: "bookup",
        CalendarEngine.OUTLOOK_IFRAME: "browser",
        CalendarEngine.DATE_PARAM: "brp_exigo",
        CalendarEngine.FORUMBOOKING: "forumbooking",
        CalendarEngine.SPORTELLO: "sportello",
        CalendarEngine.TEAMUP_ICAL: "ical",
        CalendarEngine.GENERIC_ICAL: "ical",
    }
    return _MAP.get(strategy.engine)
