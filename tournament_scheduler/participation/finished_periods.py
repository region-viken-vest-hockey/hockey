"""Shortages from a period in which no tournament can be played any more.

Nobody can make up for too few tournaments before Christmas once Christmas has come, so such a
shortage is history. It is still counted, but apart from those that somebody can do something about.

A period ends with the last day on which a tournament may be played, not with the last one that is
planned: an extra tournament can still help a team until then, also when one is cancelled.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from datetime import date, timedelta
from typing import Any

from tournament_scheduler.planning.completion import split_completed
from tournament_scheduler.planning.half import tournament_half

from .targets import SEASON_SCOPE

LAST_PLAYABLE_DATE = "last_playable_date"
_SATURDAY = 5


def last_playable_dates(
    window: tuple[date | None, date | None],
    forbidden: Collection[date],
    split: date | None,
    tournaments: Iterable[Mapping[str, Any]],
) -> dict[str, str]:
    """Return the last possible day of play in each period and in the whole season.

    That is a weekend day in the season *window* that no rule forbids, or a later day on which a
    tournament is planned all the same. Without a window nothing is known to be over.
    """

    first, last = window
    if first is None or last is None:
        return {}
    days = {first + timedelta(days=offset) for offset in range((last - first).days + 1)}
    playable = {day for day in days if day.weekday() >= _SATURDAY and day not in forbidden}
    playable |= {date.fromisoformat(str(t["date"])) for t in tournaments if t.get("date") and not t.get("cancelled")}
    found: dict[str, str] = {}
    for day in sorted(playable):
        found[tournament_half(day, split)] = found[SEASON_SCOPE] = day.isoformat()
    return found


def with_last_playable_date(rows: Iterable[Mapping[str, Any]], last: Mapping[str, str]) -> list[dict[str, Any]]:
    """Add the last possible day of play to each participation row."""

    dated = []
    for row in rows:
        day = last.get(str(row.get("half") or row.get("period") or SEASON_SCOPE))
        dated.append({**row, **({LAST_PLAYABLE_DATE: day} if day else {})})
    return dated


def split_finished(
    rows: Iterable[Mapping[str, Any]], as_of: str | date | None
) -> tuple[list[Any], list[Any]]:
    """Split dated rows into those that can still be helped and those whose period is over."""

    return split_completed(rows, as_of, date_key=LAST_PLAYABLE_DATE)


__all__ = ["LAST_PLAYABLE_DATE", "last_playable_dates", "split_finished", "with_last_playable_date"]
