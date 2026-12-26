"""Norwegian labels shared by the public change page and the club messages."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Mapping

from tournament_scheduler.html.data_computation import _OSLO_TZ

UNKNOWN = "ukjent"

_WEEKDAYS = ("mandag", "tirsdag", "onsdag", "torsdag", "fredag", "lørdag", "søndag")
_MONTHS = (
    "januar", "februar", "mars", "april", "mai", "juni",
    "juli", "august", "september", "oktober", "november", "desember",
)


def date_label(value: Any) -> str:
    try:
        day = date.fromisoformat(str(value))
    except ValueError:
        return UNKNOWN
    return f"{_WEEKDAYS[day.weekday()]} {day.day}. {_MONTHS[day.month - 1]} {day.year}"


def local_publication_time(value: Any) -> datetime | None:
    """A publication time as Norwegian local time, or ``None`` when it cannot be read."""

    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return moment.astimezone(_OSLO_TZ) if moment.tzinfo is not None else None


def time_label(value: Any) -> str:
    """A publication time in Norwegian local time, or ``""`` when it cannot be read."""

    local = local_publication_time(value)
    return f"{local.day}. {_MONTHS[local.month - 1]} {local.year} kl. {local:%H:%M}" if local else ""


def interval_label(facts: Mapping[str, Any]) -> str:
    start, end = facts.get("start_time"), facts.get("end_time")
    if start and end:
        return f"{start}–{end}"
    return str(start or UNKNOWN)


__all__ = ["UNKNOWN", "date_label", "interval_label", "local_publication_time", "time_label"]
