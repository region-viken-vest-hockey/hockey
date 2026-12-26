"""The planner's running counters: who has played, met and hosted how often."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from typing import TYPE_CHECKING, Dict, List, Optional, Sequence

from tournament_scheduler.models import Game, SeasonPlan, Team, overlapping_age_groups
from tournament_scheduler.planning import half as planning_half

if TYPE_CHECKING:
    from tournament_scheduler.planning.season_planner import SeasonPlanner

# Every counter a date-schedule search changes while it tries out a season.
_SEARCH_COUNTERS = (
    "_month_counts",
    "_hosting_days_by_club_month",
    "_tournament_participations",
    "_running_game_counts",
    "_opponent_history",
    "_invite_counts",
    "_grouped_with",
    "_team_last_date",
    "_team_game_counts",
    "_club_cap_overrides",
)


def reset_search_counters(planner: SeasonPlanner) -> None:
    """Start every counter a search relies on from zero."""
    planner._month_counts = {}
    planner._hosting_days_by_club_month = {}
    planner._tournament_participations = _zero_per_team(planner)
    planner._running_game_counts = {}
    planner._opponent_history = {}
    planner._invite_counts = _zero_per_team(planner)
    planner._grouped_with = {}
    planner._team_last_date = {}
    planner._team_game_counts = {}
    planner._club_cap_overrides = 0


@contextmanager
def isolated_search_counters(planner: SeasonPlanner) -> Iterator[None]:
    """Try out a season from zero, then put the planner's own counters back."""
    saved = {name: getattr(planner, name) for name in _SEARCH_COUNTERS}
    reset_search_counters(planner)
    try:
        yield
    finally:
        for name, value in saved.items():
            setattr(planner, name, value)


def reset_half_participations(planner: SeasonPlanner) -> None:
    planner._tournament_participations_by_half = {
        "before_christmas": _zero_per_team(planner),
        "after_christmas": _zero_per_team(planner),
    }


def _zero_per_team(planner: SeasonPlanner) -> Dict[str, int]:
    return {planner._team_key(team): 0 for team in planner.roster.teams}


def record_month(planner: SeasonPlanner, tournament_date: date) -> None:
    key = (tournament_date.year, tournament_date.month)
    planner._month_counts[key] = planner._month_counts.get(key, 0) + 1


def release_month(planner: SeasonPlanner, tournament_date: date) -> None:
    """Undo ``record_month`` for a tournament that left *tournament_date*."""
    key = (tournament_date.year, tournament_date.month)
    count = planner._month_counts.get(key, 0)
    if count <= 1:
        planner._month_counts.pop(key, None)
    else:
        planner._month_counts[key] = count - 1


def check_overlap_collision(
    planner: SeasonPlanner,
    tournament_date: date,
    age_group: str,
    scheduled_by_date: Dict[date, List[str]],
) -> Optional[str]:
    for existing in scheduled_by_date.get(tournament_date, []):
        if age_group in overlapping_age_groups(existing) or existing in overlapping_age_groups(age_group):
            return existing
    return None


def record_grouping(
    planner: SeasonPlanner,
    participants: Sequence[Team],
    period: Optional[str] = None,
    games: Sequence[Game] | None = None,
) -> None:
    labels = [planner._team_key(team) for team in participants]
    if games is None:
        games_added_by_key: Dict[str, int] | None = None
        games_added = max(0, len(participants) - 1)
    else:
        games_added_by_key = {}
        for game in games:
            games_added_by_key[planner._team_key(game.home)] = games_added_by_key.get(planner._team_key(game.home), 0) + 1
            games_added_by_key[planner._team_key(game.away)] = games_added_by_key.get(planner._team_key(game.away), 0) + 1
        games_added = 0
    half_participations = (
        planner._tournament_participations_by_half.get(period)
        if period in ("before_christmas", "after_christmas")
        else None
    )
    for team in participants:
        key = planner._team_key(team)
        planner._invite_counts[key] = planner._invite_counts.get(key, 0) + 1
        planner._tournament_participations[key] = planner._tournament_participations.get(key, 0) + 1
        if half_participations is not None:
            half_participations[key] = half_participations.get(key, 0) + 1
        grouped = planner._grouped_with.setdefault(key, set())
        grouped.update(label for label in labels if label != key)
        added = (
            games_added_by_key.get(key, 0)
            if games_added_by_key is not None
            else games_added
        )
        planner._running_game_counts[key] = planner._running_game_counts.get(key, 0) + added


def record_opponent_history(planner: SeasonPlanner, games: Sequence[Game]) -> None:
    for game in games:
        if game.home is None or game.away is None:
            continue
        pair = frozenset((planner._team_key(game.home), planner._team_key(game.away)))
        planner._opponent_history[pair] = planner._opponent_history.get(pair, 0) + 1


def recompute_tournament_participations(planner: SeasonPlanner, plan: SeasonPlan) -> None:
    """Repopulate ``_tournament_participations``/``_tournament_participations_by_half``
    directly from ``plan.tournaments`` (non-cancelled tournaments only).

    For use outside the incremental ``build()`` flow -- e.g. after a
    post-export manual patch has changed tournament membership -- where
    there is no per-selection bookkeeping to reuse. Mirrors
    ``planning.contract.verify_candidate``'s own participation counting
    so the two stay consistent.
    """
    planner._tournament_participations = _zero_per_team(planner)
    reset_half_participations(planner)
    split_date: Optional[date] = None
    if plan.start_date and plan.end_date:
        split_date = planner._christmas_split_date(plan.start_date, plan.end_date)
    for tournament in plan.tournaments:
        if tournament.cancelled:
            continue
        half = planning_half.tournament_half(tournament.date, split_date) if split_date else None
        for team in tournament.teams:
            key = planner._team_key(team)
            planner._tournament_participations[key] = planner._tournament_participations.get(key, 0) + 1
            if half in planner._tournament_participations_by_half:
                planner._tournament_participations_by_half[half][key] = (
                    planner._tournament_participations_by_half[half].get(key, 0) + 1
                )
