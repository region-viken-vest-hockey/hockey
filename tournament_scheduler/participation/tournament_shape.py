"""The shape one tournament must have, given the teams that are away from it.

A team that has left its age group makes the registered pool smaller. A team that is absent from
one tournament leaves the pool as it is, but its place in that tournament may stay empty: nobody
has to find another team for a child who is ill on Friday. The place may still be filled.
Two teams must be left, or there is no game to play.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from tournament_scheduler.participation.withdrawals import teams_away_from_tournament
from tournament_scheduler.shape.effective_shape import EffectiveTournamentShape, compute_effective_tournament_shape

#: With fewer teams there is no game to play, so the tournament has to be cancelled instead.
MIN_TEAMS = 2


def tournament_shape(
    problem: Mapping[str, Any] | None,
    tournament_id: str,
    age_group: str,
    day: str | None,
    *,
    registered_count: int,
    configured_rounds: int | None,
    parallel_game_capacity: int | None,
    field_with_guests: int = 0,
) -> EffectiveTournamentShape:
    """The effective shape of *tournament_id*; ``registered_count`` is the whole registered pool.

    Guests are not registered. ``field_with_guests`` is the size of a field that holds guests, so
    that a field larger than the registered pool plays the rounds its own size supports.
    """

    left, absent = teams_away_from_tournament(problem, tournament_id, age_group, day)

    def shape(available: int) -> EffectiveTournamentShape:
        return compute_effective_tournament_shape(
            age_group,
            max(0, available),
            configured_rounds=configured_rounds,
            parallel_game_capacity=parallel_game_capacity,
        )

    full = shape(max(registered_count - left, field_with_guests))
    if not absent:
        return full
    return shape(max(full.effective_team_count - absent, min(full.effective_team_count, MIN_TEAMS)))


__all__ = ["MIN_TEAMS", "tournament_shape"]
