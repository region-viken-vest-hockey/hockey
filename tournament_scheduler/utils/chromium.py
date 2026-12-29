"""Start the headless Chromium that the calendar scrapers use.

Playwright only starts the browser build pinned to its own version. A managed
machine, such as a cloud session, can provide another build and forbid downloads.
When the pinned build is missing, use the Chromium that such a machine provides
under ``PLAYWRIGHT_BROWSERS_PATH``. Any other failure is raised unchanged.

The club sites choose date format and week from the browser's language and time zone,
so a page never uses the machine's own settings. Each scraper asks for the language its
parser reads: Forumbooking with English dates loses every past week, and Outlook in
Norwegian loses every booking. In UTC, BookUp loses a whole week.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from playwright.sync_api import Browser, Page, Playwright

_MISSING_BUILD = "Executable doesn't exist"


def launch_chromium(playwright: Playwright) -> Browser:
    """Launch headless Chromium, falling back to the machine's own build."""
    try:
        return playwright.chromium.launch(headless=True)
    except Exception as exc:
        provided = _provided_chromium()
        if _MISSING_BUILD not in str(exc) or provided is None:
            raise
    return playwright.chromium.launch(headless=True, executable_path=provided)


def open_page(browser: Browser, *, locale: str = "en-US", **options: Any) -> Page:
    """Open a page in Norwegian time and the given language, whatever the machine uses."""
    return browser.new_page(locale=locale, timezone_id="Europe/Oslo", **options)


def _provided_chromium() -> str | None:
    root = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "")
    candidate = Path(root) / "chromium"
    return str(candidate) if root and candidate.is_file() else None
