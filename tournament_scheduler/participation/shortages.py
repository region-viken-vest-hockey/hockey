"""One shortage for each club, age group and scope, from the per-team participation rows.

Several teams of one club, or both a team and its club pool, can report the same missing
places. Audit, readiness and the rules page count the shortage once and keep the team
rows as drill-down. This module only groups rows that
:mod:`tournament_scheduler.participation.targets` already classified.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from typing import Any

from .targets import AVOIDABLE, BOUNDED_SEARCH_EXHAUSTED, OPERATOR_ACCEPTED, PROVEN_INFEASIBLE, SEASON_SCOPE

#: A shortage takes the state of its most actionable team row.
_MOST_ACTIONABLE_FIRST = (AVOIDABLE, BOUNDED_SEARCH_EXHAUSTED, OPERATOR_ACCEPTED, PROVEN_INFEASIBLE)
#: Nothing remains to be done about these: no capacity exists, or an operator accepted it.
SETTLED_AVOIDABILITY = frozenset({OPERATOR_ACCEPTED, PROVEN_INFEASIBLE})


def is_settled(row: Mapping[str, Any]) -> bool:
    """Whether a deviation is explained. An unknown or exhausted search is never proof."""

    return str(row.get("avoidability") or "") in SETTLED_AVOIDABILITY


def club_shortages(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Group unresolved under-target team rows; an intra-club imbalance is not a shortage."""

    groups: dict[tuple[str, str, str], list[Mapping[str, Any]]] = {}
    for row in rows:
        if row.get("counts_as_unresolved_shortfall", True):
            scope = str(row.get("half") or row.get("period") or SEASON_SCOPE)
            key = (str(row.get("club") or ""), str(row.get("age_group") or ""), scope)
            groups.setdefault(key, []).append(row)
    return [
        {
            "club": club,
            "age_group": age_group,
            "scope": scope,
            "avoidability": _state(members),
            "missing": _missing(members),
        }
        for (club, age_group, scope), members in sorted(groups.items())
    ]


def open_shortages(shortages: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The shortages that still need action or a decision."""

    return [shortage for shortage in shortages if not is_settled(shortage)]


def count_by_avoidability(shortages: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    return dict(sorted(Counter(str(shortage["avoidability"]) for shortage in shortages).items()))


def _state(members: list[Mapping[str, Any]]) -> str:
    states = {str(row.get("avoidability") or BOUNDED_SEARCH_EXHAUSTED) for row in members}
    return next((state for state in _MOST_ACTIONABLE_FIRST if state in states), BOUNDED_SEARCH_EXHAUSTED)


def _missing(members: list[Mapping[str, Any]]) -> int:
    pool = members[0].get("club_pool")
    if isinstance(pool, Mapping) and isinstance(pool.get("club_pool_deviation"), int):
        return abs(pool["club_pool_deviation"])
    return sum(_places(row.get("target")) - _places(row.get("actual")) for row in members)


def _places(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


__all__ = ["SETTLED_AVOIDABILITY", "club_shortages", "count_by_avoidability", "is_settled", "open_shortages"]
