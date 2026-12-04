"""Host/arena combinations for slot discovery.

Calendar evidence is recorded per host club, not per arena, so a window applies
to the host's calendar as a whole. A combination is rejected when the arena
belongs to a different known club or conflicts with another request.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from tournament_scheduler.clubs.distances import arena_to_club
from tournament_scheduler.clubs.registry import canonicalize_club_name

EVIDENCE_SCOPE = "host_club"


def resolve_hosts(tournament: Mapping[str, Any], requested: Sequence[tuple[str, str]]) -> list[dict[str, Any]]:
    """The original host/arena first, then each additional distinct combination."""

    chosen: dict[str, str] = {}
    original = (str(tournament.get("host_club") or ""), str(tournament.get("arena") or ""))
    for club, arena in [original, *requested]:
        club, arena = canonicalize_club_name(club), arena.strip()
        if not club or not arena:
            raise ValueError("Every host needs a club and an explicit arena")
        if chosen.get(club, arena) != arena:
            raise ValueError(
                f"Conflicting arenas for host {club}: {chosen[club]!r} and {arena!r}; "
                "calendar evidence is per host club, request one arena per host"
            )
        owner = arena_to_club(arena)
        if owner and owner != club:
            raise ValueError(f"Arena {arena!r} belongs to {owner}, not host {club}")
        chosen[club] = arena
    return [
        {"host_club": club, "arena": arena, "arena_owner": arena_to_club(arena), "evidence_scope": EVIDENCE_SCOPE}
        for club, arena in chosen.items()
    ]
