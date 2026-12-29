"""The shape one tournament must have, given the teams that are away from it.

A team that has left its age group makes the registered pool smaller. A team that is absent from
one tournament leaves the pool as it is, but its place in that tournament may stay empty: nobody
has to find another team for a child who is ill on Friday. The place may still be filled.
Two teams must be left, or there is no game to play.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from tournament_scheduler.participation.withdrawals import teams_away_from_tournament
from tournament_scheduler.shape.effective_shape import EffectiveTournamentShape, compute_effective_tournament_shape
from tournament_scheduler.shape.guest_slots import active_guest_slot_count, guest_teams, rvv_team_count

#: With fewer teams there is no game to play, so the tournament has to be cancelled instead.
MIN_TEAMS = 2


def field_with_guest_places(registered: int, guest_places: int, guests: int) -> int:
    """The places of a field with *guests* or *guest_places* (reserved), and 0 when it has neither."""
    return registered + max(guest_places, guests) if guest_places or guests else 0


def guest_field_size(tournament: Mapping[str, Any]) -> int:
    """The places of a field that holds guests or guest reservations, and 0 for any other field."""
    return field_with_guest_places(
        rvv_team_count(tournament), active_guest_slot_count(tournament), len(guest_teams(tournament))
    )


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

    Guests are not registered. ``field_with_guests`` (see :func:`guest_field_size`) is the field as
    it stands, after any absent team has left it. When guests make it larger than the registered
    teams can, the shape is the one the field itself supports.
    """

    left, absent = teams_away_from_tournament(problem, tournament_id, age_group, day)

    def shape(available: int) -> EffectiveTournamentShape:
        return compute_effective_tournament_shape(
            age_group,
            max(0, available),
            configured_rounds=configured_rounds,
            parallel_game_capacity=parallel_game_capacity,
        )

    result = shape(registered_count - left)
    if absent:
        result = shape(max(result.effective_team_count - absent, min(result.effective_team_count, MIN_TEAMS)))
    if field_with_guests <= result.effective_team_count:
        return result
    return replace(shape(field_with_guests), registered_team_count=max(0, registered_count - left))


__all__ = ["MIN_TEAMS", "field_with_guest_places", "guest_field_size", "tournament_shape"]
