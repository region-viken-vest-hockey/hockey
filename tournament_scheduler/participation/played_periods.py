"""Shortages from a period where every tournament has been played.

Nobody can give a team a place in a tournament that is over, so such a shortage is history. It is
still counted, but apart from the shortages that somebody can do something about.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date, timedelta
from typing import Any

from tournament_scheduler.planning.completion import split_completed
from tournament_scheduler.planning.half import tournament_half

from .targets import SEASON_SCOPE

LAST_TOURNAMENT = "last_tournament_date"
_BEFORE = "before_christmas"


def last_tournament_dates(
    tournaments: Iterable[Mapping[str, Any]], split: date | None
) -> dict[tuple[str, str], str]:
    """Return the last day of play for each age group and period, and for its whole season."""

    last: dict[tuple[str, str], str] = {}
    for tournament in tournaments:
        day = str(tournament.get("date") or "")
        if tournament.get("cancelled") or not day:
            continue
        age_group = str(tournament.get("age_group") or "")
        for scope in (str(tournament_half(date.fromisoformat(day), split)), SEASON_SCOPE):
            last[age_group, scope] = max(last.get((age_group, scope), ""), day)
    if split is not None:
        for age_group in {key[0] for key in last}:
            last.setdefault((age_group, _BEFORE), (split - timedelta(days=1)).isoformat())
    return last


def with_last_tournament_date(
    rows: Iterable[Mapping[str, Any]], tournaments: Iterable[Mapping[str, Any]], split: date | None
) -> list[dict[str, Any]]:
    """Add the last day of play to each participation row whose period has one."""

    last = last_tournament_dates(tournaments, split)
    dated = []
    for row in rows:
        scope = str(row.get("half") or row.get("period") or SEASON_SCOPE)
        day = last.get((str(row.get("age_group") or ""), scope))
        dated.append({**row, **({LAST_TOURNAMENT: day} if day else {})})
    return dated


def split_played(
    rows: Iterable[Mapping[str, Any]], as_of: str | date | None
) -> tuple[list[Any], list[Any]]:
    """Split dated rows into those that can still be helped and those whose period is over."""

    return split_completed(rows, as_of, date_key=LAST_TOURNAMENT)


__all__ = ["LAST_TOURNAMENT", "last_tournament_dates", "split_played", "with_last_tournament_date"]
