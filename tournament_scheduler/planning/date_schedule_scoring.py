"""Scores for one candidate date and for a complete date schedule."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Dict, List, Optional, Sequence, Set, Tuple

from tournament_scheduler.models import DatePreference, Team, overlapping_age_groups
from tournament_scheduler.planning.planner_counters import isolated_search_counters

if TYPE_CHECKING:
    from tournament_scheduler.planning.season_planner import SeasonPlanner


def expected_monthly_load(window_start: date, window_end: date, tournament_count: int) -> float:
    if tournament_count <= 0:
        return 0.0
    months_spanned = (window_end.year - window_start.year) * 12 + (window_end.month - window_start.month) + 1
    return tournament_count / max(1, months_spanned)


def month_load_ratio(planner: SeasonPlanner, tournament_date: date, expected_per_month: float) -> float:
    if expected_per_month <= 0:
        return 0.0
    key = (tournament_date.year, tournament_date.month)
    return planner._month_counts.get(key, 0) / expected_per_month


def score_candidate_date(
    planner: SeasonPlanner,
    candidate_date: date,
    age_group: str,
    candidate_participants: Sequence[Team],
    expected_per_month: float,
    tournament_weight: float = 0.0,
    date_preferences: Optional[List[DatePreference]] = None,
) -> float:
    # Penalise dates where all clubs would exceed the monthly hosting-day cap.
    # Predict the most likely host as the club with the fewest distinct hosting
    # days in the candidate month so far (i.e. least loaded). If even that club
    # already has max_hosting_days_per_month days (none of which is the candidate
    # date itself), return a large penalty to steer date selection away.
    if planner.club_arenas and planner.max_hosting_days_per_month is not None and planner.max_hosting_days_per_month > 0:
        month_key = (candidate_date.year, candidate_date.month)
        min_days = None
        for club in planner.club_arenas:
            days = planner._hosting_days_by_club_month.get((club, month_key), set())
            day_count = len(days - {candidate_date})
            if min_days is None or day_count < min_days:
                min_days = day_count
        if min_days is not None and min_days >= planner.max_hosting_days_per_month:
            return 1e6

    repeat_penalty = 0.0
    participants = list(candidate_participants)
    if len(participants) >= 2:
        pair_count = 0
        repeat_total = 0
        for i, team_a in enumerate(participants):
            for team_b in participants[i + 1 :]:
                pair = frozenset((planner._team_key(team_a), planner._team_key(team_b)))
                repeat_total += planner._opponent_history.get(pair, 0)
                pair_count += 1
        if pair_count:
            repeat_penalty = repeat_total / pair_count

    month_penalty = max(0.0, planner.month_load_ratio(candidate_date, expected_per_month) - 1.0)

    # Compute the subjective weight term (positive = penalise, negative = reward).
    # Cap magnitude to 2x the larger organic penalty so weights influence but
    # cannot completely override structural constraints.
    prefs = date_preferences if date_preferences is not None else planner.date_preferences
    date_pref_total = sum(
        p.vekt for p in prefs if p.fra <= candidate_date <= p.til
    )
    raw_weight = tournament_weight + date_pref_total
    cap = max(abs(repeat_penalty), abs(month_penalty)) * 2
    if cap > 0.0:
        if raw_weight > cap:
            raw_weight = cap
        elif raw_weight < -cap:
            raw_weight = -cap

    return repeat_penalty + month_penalty + raw_weight


def _month_penalty(month_counts: Dict[Tuple[int, int], int], expected_per_month: float) -> float:
    if not month_counts:
        return 0.0
    return sum(abs(count - expected_per_month) for count in month_counts.values()) / len(month_counts)


def _overlapping_pairs(by_date: Dict[date, List[str]]) -> float:
    """Count pairs of age groups that share players and landed on one date."""
    return float(
        sum(
            age_group in overlapping_age_groups(other) or other in overlapping_age_groups(age_group)
            for groups in by_date.values()
            for i, age_group in enumerate(groups)
            for other in groups[i + 1 :]
        )
    )


def position_penalty_lower_bound(
    planner: SeasonPlanner,
    scheduled: Sequence[Tuple[date, str]],
    window_start: date,
    window_end: date,
) -> float:
    """Cheap lower bound on `_score_date_schedule`, from positions alone.

    `month_penalty` and `overlap_penalty` depend only on which dates and
    age groups are scheduled, not on which teams get picked to play, so
    they can be computed directly without replaying participant
    selection. Since `repeat_penalty` is always >= 0, this sum is a exact
    lower bound on the full score — used to skip a full
    `_score_date_schedule` replay for candidates that cannot possibly
    beat the current best.
    """
    if not scheduled:
        return 0.0

    month_counts: Dict[Tuple[int, int], int] = {}
    by_date: Dict[date, List[str]] = {}
    for tournament_date, age_group in scheduled:
        month_key = (tournament_date.year, tournament_date.month)
        month_counts[month_key] = month_counts.get(month_key, 0) + 1
        by_date.setdefault(tournament_date, []).append(age_group)

    expected_per_month = planner._expected_monthly_load(window_start, window_end, len(scheduled))
    month_penalty = _month_penalty(month_counts, expected_per_month)

    overlap_penalty = _overlapping_pairs(by_date)

    return month_penalty + overlap_penalty * 100.0


def score_date_schedule(
    planner: SeasonPlanner,
    scheduled: Sequence[Tuple[date, str]],
    window_start: date,
    window_end: date,
) -> float:
    """Score a fully chosen date list by replaying the season state."""
    if not scheduled:
        return 0.0

    with isolated_search_counters(planner):
        by_date: Dict[date, List[str]] = {}
        teams_used_today_by_age_group: Dict[Tuple[date, str], Set[str]] = {}
        sorted_schedule = sorted(scheduled, key=lambda item: (item[0], item[1]))
        for tournament_date, age_group in sorted_schedule:
            # Mirror build_plan's same-date exclusion so a
            # schedule with two same-age-group tournaments on one date is
            # scored against realistic (non-duplicated) participant
            # picks, not double-counted teams.
            already_used_today = teams_used_today_by_age_group.get((tournament_date, age_group))
            participants = list(
                planner._select_participants(age_group, exclude_team_keys=already_used_today)
            )
            teams_used_today_by_age_group.setdefault((tournament_date, age_group), set()).update(
                planner._team_key(team) for team in participants
            )
            if participants:
                parallel_games = planner._parallel_games_for(age_group)
                games = planner._generate_tournament_games(age_group, participants, parallel_games)
                planner._record_grouping(participants, games=games)
                planner._record_opponent_history(games)
            planner._record_month(tournament_date)
            by_date.setdefault(tournament_date, []).append(age_group)

        expected_per_month = planner._expected_monthly_load(window_start, window_end, len(sorted_schedule))
        month_penalty = _month_penalty(planner._month_counts, expected_per_month)

        overlap_penalty = _overlapping_pairs(by_date)

        repeat_penalty = sum(max(0, count - 1) for count in planner._opponent_history.values())
        return month_penalty + overlap_penalty * 100.0 + repeat_penalty

