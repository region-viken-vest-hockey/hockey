"""Norwegian wall-clock time to UTC conversion."""

from __future__ import annotations

from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo

OSLO_TZ = ZoneInfo("Europe/Oslo")


def oslo_to_utc(day: date, hour: int, minute: int = 0) -> datetime:
    """Return the UTC instant of a Norwegian local clock time on *day*."""
    return datetime.combine(day, time(hour, minute), tzinfo=OSLO_TZ).astimezone(timezone.utc)
