"""Scores, game counts and collisions measured on a finished plan."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Dict, Set

from tournament_scheduler.booking.arena_conflicts import find_arena_interval_collisions
from tournament_scheduler.models import SeasonPlan

if TYPE_CHECKING:
    from tournament_scheduler.planning.season_planner import SeasonPlanner


def measure_plan(planner: SeasonPlanner, plan: SeasonPlan, expected_per_month: float) -> None:
    """Sequence shared arena days, then fill in the plan's scores."""
    sequence_failures = planner._sequence_same_arena_day_start_times(plan)
    interval_collisions = find_arena_interval_collisions(
        [
            tournament
            for tournament in plan.tournaments
            if "må plasseres manuelt" not in (tournament.manual_booking_reason or "")
        ],
        planner.ice_time_for_age_group,
    )
    plan.arena_counts = planner._arena_counts(plan.tournaments)
    plan.diversity_score = planner._diversity_score(plan.tournaments)
    plan.pairwise_matchup_score = planner._pairwise_matchup_score(plan.tournaments)
    plan.month_balance_score = planner._month_balance_score(expected_per_month)
    plan.arena_day_collisions = interval_collisions + sequence_failures
    planner._arena_day_collisions = list(plan.arena_day_collisions)
    if plan.arena_day_collisions:
        plan.arena_counts["_arena_day_collisions"] = len(plan.arena_day_collisions)
    else:
        plan.arena_counts.pop("_arena_day_collisions", None)
    if planner.date_preferences:
        plan.date_preference_weights = [
            {"fra": p.fra.isoformat(), "til": p.til.isoformat(), "vekt": p.vekt} for p in planner.date_preferences
        ]


def measure_game_counts(planner: SeasonPlanner, plan: SeasonPlan, skipped_age_groups: Set[str]) -> None:
    """Fill in games and last game date per team, and the spread per age group."""
    planner._compute_game_counts(plan.tournaments)
    game_counts: Dict[str, int] = {}
    last_dates: Dict[str, date] = {}
    counts_by_age_group: Dict[str, Dict[str, int]] = {}
    for team in planner.roster.teams:
        if team.age_group in skipped_age_groups:
            continue
        key = planner._team_key(team)
        count = planner._team_game_counts.get(key, 0)
        game_counts[key] = game_counts.get(key, 0) + count
        group_counts = counts_by_age_group.setdefault(team.age_group, {})
        group_counts[key] = group_counts.get(key, 0) + count
        last = planner._team_last_date.get(key)
        if last is not None and (key not in last_dates or last > last_dates[key]):
            last_dates[key] = last
    plan.team_game_counts = game_counts
    plan.team_last_game_dates = last_dates
    spreads = {
        age_group: max(counts.values()) - min(counts.values()) for age_group, counts in counts_by_age_group.items()
    }
    plan.game_count_spread_by_age_group = spreads
    if spreads:
        plan.game_count_spread = max(spreads.values())


def scan_warnings(
    planner: SeasonPlanner, plan: SeasonPlan, expected_per_month: float, free_dates: list[date]
) -> None:
    plan.fairness_gate = planner._build_fairness_gate(plan)
    planner._scan_club_load_warnings(plan.tournaments)
    planner._scan_hosting_warnings(plan)
    planner._scan_game_count_warnings(plan.start_date, plan.end_date)
    planner._scan_per_team_share_warnings(skipped_age_groups=plan.skipped_age_groups)
    planner._scan_month_load_warnings(expected_per_month, plan.start_date)
    planner._scan_feasibility_warnings(free_dates)
