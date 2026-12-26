"""Calendar facts for a test season whose clubs have a trusted calendar for every day."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

FIRST_DAY, LAST_DAY = "2000-01-01", "2099-12-31"


def known_calendars(clubs: Iterable[str]) -> dict[str, Any]:
    """The planning-problem facts that make each club's calendar trusted and complete.

    A status of ``known`` alone does not say which days were read, so no day would count as covered.
    """

    names = list(clubs)
    window = {
        "observed_start": FIRST_DAY, "observed_end": LAST_DAY,
        "requested_start": FIRST_DAY, "requested_end": LAST_DAY,
    }
    return {
        "club_calendar_status": dict.fromkeys(names, "known"),
        "club_source_integrity": dict.fromkeys(names, "complete"),
        "club_coverage_proven": dict.fromkeys(names, True),
        "club_source_integrity_details": {name: dict(window) for name in names},
    }
