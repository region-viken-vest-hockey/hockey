"""Which arenas, host clubs and start times a placement move may name.

Collision and calendar checks compare arenas and clubs by name, so a misspelled
rink would look like a rink of its own that is always free. A move may therefore
only name a schedulable arena and a club that the region or this season knows.
"""

from __future__ import annotations

from typing import Any, Mapping

from tournament_scheduler.clubs.registry import CLUB_REGISTRY, canonical_arena_name, canonicalize_club_name
from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError


_PLAIN = str.maketrans({"æ": "ae", "ø": "o", "å": "a"})


def resolve_arena(name: str, plan: Mapping[str, Any]) -> str:
    """Return the schedulable arena *name* stands for, or refuse an unknown one."""

    registered = canonical_arena_name(name)
    if registered:
        return registered
    used = _plan_values(plan, "arena")
    if name in used:
        return name
    known = sorted(used | {entry.arena for entry in CLUB_REGISTRY.values()})
    # "Tønsberghallen" and "Tonsberghallen" are the same rink to everyone who types it.
    spelled = [arena for arena in known if _plain_letters(arena) == _plain_letters(name)]
    if len(spelled) == 1:
        return spelled[0]
    raise SeasonStateError(f"unknown arena {name!r}; expected one of {', '.join(known)}")


def _plain_letters(name: str) -> str:
    return " ".join(name.casefold().translate(_PLAIN).split())


def resolve_host_club(name: str, plan: Mapping[str, Any], problem: Mapping[str, Any] | None) -> str:
    """Return the club *name* stands for, or refuse one that neither the region nor the season has."""

    canonical = canonicalize_club_name(name)
    if canonical in CLUB_REGISTRY:
        return canonical
    season_clubs = _plan_values(plan, "host_club")
    for source in (*(plan.get("tournaments") or []), problem or {}):
        season_clubs |= {str(team.get("club") or "") for team in source.get("teams") or [] if isinstance(team, Mapping)}
    season_clubs.discard("")
    if name in season_clubs:
        return name
    known = sorted(season_clubs | set(CLUB_REGISTRY))
    raise SeasonStateError(f"unknown host club {name!r}; expected one of {', '.join(known)}")


def resolve_start_time(value: str | None) -> str | None:
    """Return *value* as zero-padded ``HH:MM``, the one spelling that sorts and compares."""

    if value is None:
        return None
    try:
        hour_s, minute_s = str(value).split(":", 1)
        hour = int(hour_s)
        minute = int(minute_s)
    except (TypeError, ValueError) as exc:
        raise SeasonStateError(f"Invalid start_time: {value!r}; expected HH:MM") from exc
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise SeasonStateError(f"Invalid start_time: {value!r}; expected HH:MM")
    return f"{hour:02d}:{minute:02d}"


def _plan_values(plan: Mapping[str, Any], field: str) -> set[str]:
    return {str(tournament[field]) for tournament in plan.get("tournaments") or [] if tournament.get(field)}


__all__ = ["resolve_arena", "resolve_host_club", "resolve_start_time"]
