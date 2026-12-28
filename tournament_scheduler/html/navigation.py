"""The menu shared by the public season pages.

Clubs and parents see at most three pages: the season plan, cancelled tournaments and
registered teams. Every page made for arrangers sits behind one "For arrangører" choice, so
it stays reachable without standing between a parent and the plan.
"""

from __future__ import annotations

from html import escape
from typing import NamedTuple

from .data_computation import (
    ICON_BAR_CHART,
    ICON_CALENDAR,
    ICON_CLIPBOARD,
    ICON_USERS,
    ICON_WARNING,
)

ORGANIZER_LABEL = "For arrangører"


class _Page(NamedTuple):
    key: str
    label: str
    icon: str


_PUBLIC_PAGES = (
    _Page("season", "Sesongplan", ICON_CLIPBOARD),
    _Page("cancelled", "Avlyste turneringer", ICON_WARNING),
    _Page("input", "Påmeldte lag", ICON_USERS),
)
_ORGANIZER_PAGES = (
    _Page("report", "Regler", ICON_BAR_CHART),
    _Page("changes", "Forespurte endringer", ICON_CLIPBOARD),
    _Page("manual", "Må planlegges manuelt", ICON_WARNING),
    _Page("calendars", "Skrapede kalendere", ICON_CALENDAR),
    _Page("history", "Publiseringshistorikk", ICON_CLIPBOARD),
)


def _link(page: _Page, href: str, active: bool) -> str:
    current = ' class="active" aria-current="page"' if active else ""
    return f'<a href="{escape(href, quote=True)}"{current}><span class="nav-icon">{page.icon}</span> {page.label}</a>'


def build_menu(hrefs: dict[str, str], *, active: str = "", status_html: str = "") -> str:
    """Return the menu for the pages in *hrefs* (page key to address).

    A page without an address is left out. *status_html* is the data status line, which only
    arrangers need, so it is shown inside their part of the menu.
    """
    unknown = set(hrefs) - {page.key for page in _PUBLIC_PAGES + _ORGANIZER_PAGES}
    if unknown:
        raise ValueError(f"Unknown menu pages: {', '.join(sorted(unknown))}")

    def links(pages: tuple[_Page, ...]) -> str:
        return "".join(_link(page, hrefs[page.key], page.key == active) for page in pages if hrefs.get(page.key))

    organizer = links(_ORGANIZER_PAGES)
    if status_html:
        organizer += f'<span class="meta-nav">{status_html}</span>'
    if not organizer:
        return links(_PUBLIC_PAGES)
    inside = " active" if any(page.key == active for page in _ORGANIZER_PAGES) else ""
    return (
        f"{links(_PUBLIC_PAGES)}"
        f'<details class="nav-more"><summary class="nav-more-toggle{inside}">{ORGANIZER_LABEL}</summary>'
        f'<div class="nav-more-pages">{organizer}</div></details>'
    )
