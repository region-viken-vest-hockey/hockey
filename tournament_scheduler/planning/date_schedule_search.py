"""Season-wide best-first date search and its hill-climbing repair pass."""

from __future__ import annotations

from contextlib import nullcontext
from datetime import date, timedelta
from typing import TYPE_CHECKING, Dict, List, Optional, Sequence, Set, Tuple

from tournament_scheduler.models import Team, overlapping_age_groups
from tournament_scheduler.planning.planner_counters import isolated_search_counters
from tournament_scheduler.utils.progress import report_progress

if TYPE_CHECKING:
    from tournament_scheduler.planning.season_planner import SeasonPlanner


def build_global_date_schedule(
    planner: SeasonPlanner,
    age_groups: Sequence[str],
    free_dates: Sequence[date],
    window_start: date,
    window_end: date,
    target_counts: Dict[str, int],
    *,
    continue_from_current_state: bool = False,
) -> Tuple[List[Tuple[date, str]], float]:
    """Rebuild the date list with a season-wide best-first optimisation pass."""
    with nullcontext() if continue_from_current_state else isolated_search_counters(planner):
        return _search_and_repair(planner, age_groups, free_dates, window_start, window_end, target_counts)


def _search_and_repair(
    planner: SeasonPlanner,
    age_groups: Sequence[str],
    free_dates: Sequence[date],
    window_start: date,
    window_end: date,
    target_counts: Dict[str, int],
) -> Tuple[List[Tuple[date, str]], float]:
    remaining_by_age_group = {ag: count for ag, count in target_counts.items() if count > 0}
    used_dates_by_age_group: Dict[str, Set[date]] = {ag: set() for ag in remaining_by_age_group}
    scheduled_age_groups_by_date: Dict[date, List[str]] = {}
    predicted_host_total: Dict[str, int] = {club: 0 for club in planner.club_arenas}
    scheduled: List[Tuple[date, str]] = []
    total_score = 0.0
    total_days = max(1, (window_end - window_start).days)
    expected_per_month = planner._expected_monthly_load(
        window_start,
        window_end,
        sum(remaining_by_age_group.values()),
    )

    total_remaining = sum(remaining_by_age_group.values())
    placed_count = 0
    while any(remaining_by_age_group.values()):
        best_choice: Optional[Tuple[float, date, str, List[Team]]] = None
        if placed_count == 0 or placed_count % 10 == 0:
            report_progress(
                f"[plan] Optimalisering: {placed_count}/{total_remaining} turneringer plassert...",
            )
        for age_group in age_groups:
            remaining = remaining_by_age_group.get(age_group, 0)
            if remaining <= 0:
                continue

            target_count = max(1, target_counts.get(age_group, 1))
            slot_index = target_count - remaining
            bucket_span = total_days / target_count
            bucket_center = window_start + timedelta(days=int((slot_index + 0.5) * bucket_span))
            half_span_days = max(1.0, bucket_span / 2)
            predicted_participants = list(planner._select_participants(age_group))

            for tournament_date in free_dates:
                spread_penalty = abs((tournament_date - bucket_center).days) / half_span_days
                same_day_penalty = len(scheduled_age_groups_by_date.get(tournament_date, [])) * 50.0
                overlap_penalty = 0.0
                for existing in scheduled_age_groups_by_date.get(tournament_date, []):
                    if (
                        age_group in overlapping_age_groups(existing)
                        or existing in overlapping_age_groups(age_group)
                    ):
                        overlap_penalty += 100.0

                # A date already used by this same age group is
                # not forbidden -- required participation volume can
                # exceed the number of distinct free dates, in which case
                # parallel same-age-group pools on one date are the
                # correct outcome. Penalize reuse so a fresh date is still
                # preferred whenever one is available, without ever
                # dropping requested tournament volume.
                own_repeat_penalty = (
                    200.0
                    if tournament_date in used_dates_by_age_group.setdefault(age_group, set())
                    else 0.0
                )

                diversity_penalty = planner._score_candidate_date(
                    tournament_date,
                    age_group,
                    predicted_participants,
                    expected_per_month,
                    tournament_weight=planner.preferanse_vekt_by_age_group.get(age_group, 0.0),
                )
                score = (
                    spread_penalty
                    + same_day_penalty
                    + overlap_penalty
                    + own_repeat_penalty
                    + diversity_penalty
                )
                if best_choice is None or score < best_choice[0] or (
                    score == best_choice[0]
                    and (tournament_date, age_group) < (best_choice[1], best_choice[2])
                ):
                    best_choice = (score, tournament_date, age_group, predicted_participants)

        if best_choice is None:
            break

        score, tournament_date, age_group, participants = best_choice
        total_score += score
        scheduled.append((tournament_date, age_group))
        used_dates_by_age_group.setdefault(age_group, set()).add(tournament_date)
        scheduled_age_groups_by_date.setdefault(tournament_date, []).append(age_group)
        if participants:
            parallel_games = planner._parallel_games_for(age_group)
            games = planner._generate_tournament_games(age_group, participants, parallel_games)
            planner._record_grouping(participants, games=games)
            planner._record_opponent_history(games)
        planner._record_month(tournament_date)
        if predicted_host_total:
            predicted_host = min(predicted_host_total, key=predicted_host_total.__getitem__)
            month_key = (tournament_date.year, tournament_date.month)
            club_month_key = (predicted_host, month_key)
            planner._hosting_days_by_club_month.setdefault(club_month_key, set()).add(tournament_date)
            predicted_host_total[predicted_host] += 1
        remaining_by_age_group[age_group] -= 1
        placed_count += 1

    report_progress(f"[plan] Optimalisering: ferdig ({placed_count}/{total_remaining})")
    report_progress("[plan] Optimalisering: starter forbedringsanalyse...")
    repaired_schedule, repaired_score = planner._repair_date_schedule(
        scheduled,
        free_dates,
        window_start,
        window_end,
    )
    report_progress(f"[plan] Optimalisering: forbedring ferdig ({len(repaired_schedule)}/{total_remaining})")
    return repaired_schedule, repaired_score


def repair_date_schedule(
    planner: SeasonPlanner,
    scheduled: Sequence[Tuple[date, str]],
    free_dates: Sequence[date],
    window_start: date,
    window_end: date,
    max_passes: int = 3,
) -> Tuple[List[Tuple[date, str]], float]:
    """Apply a small hill-climbing repair pass to a tentative date schedule.

    The planner is mostly greedy, so this helper gives it a narrow chance to
    revisit earlier choices when a later collision or repeat penalty makes a
    local swap score better.
    """
    if not scheduled:
        return [], 0.0

    best_schedule = sorted(scheduled, key=lambda item: (item[0], item[1]))
    best_score = planner._score_date_schedule(best_schedule, window_start, window_end)
    free_dates_sorted = sorted(set(free_dates))
    if len(best_schedule) < 2 or len(free_dates_sorted) < 2:
        return best_schedule, best_score

    total_passes = max(1, max_passes)
    for pass_index in range(1, total_passes + 1):
        report_progress(f"[plan] Optimalisering: forbedringsrunde {pass_index}/{total_passes}...")
        improved = False
        # Duplicate (date, age_group) slots must only come
        # from genuine volume need in the initial greedy/global builder
        # (see `_build_global_date_schedule`'s `own_repeat_penalty`), not
        # from this later hill-climbing pass -- the repair pass just
        # reorders an already-feasible schedule for score improvement, so
        # it must keep excluding dates already used by an age group here,
        # or it will happily invent unneeded duplicates (collapsing a
        # tournament's participant pool to zero) whenever that scores
        # better on unrelated dimensions like month-load balance.
        age_group_dates: Dict[str, Set[date]] = {}
        for tournament_date, age_group in best_schedule:
            age_group_dates.setdefault(age_group, set()).add(tournament_date)

        for index, (current_date, age_group) in enumerate(best_schedule):
            used_dates = age_group_dates.get(age_group, set())
            for candidate_date in free_dates_sorted:
                if candidate_date == current_date or candidate_date in used_dates:
                    continue

                candidate_schedule = list(best_schedule)
                candidate_schedule[index] = (candidate_date, age_group)
                candidate_schedule.sort(key=lambda item: (item[0], item[1]))

                # month_penalty + overlap_penalty*100 is an exact lower bound on the
                # full score (repeat_penalty >= 0), computable without replaying
                # participant selection. Skip the expensive full replay whenever the
                # bound alone already rules out both acceptance branches below.
                lower_bound = planner._position_penalty_lower_bound(
                    candidate_schedule, window_start, window_end
                )
                if lower_bound > best_score + 1e-9:
                    continue

                candidate_score = planner._score_date_schedule(
                    candidate_schedule,
                    window_start,
                    window_end,
                )
                if candidate_score + 1e-9 < best_score or (
                    abs(candidate_score - best_score) <= 1e-9 and candidate_schedule < best_schedule
                ):
                    best_schedule = candidate_schedule
                    best_score = candidate_score
                    improved = True
                    break
            if improved:
                break

        if not improved:
            report_progress(f"[plan] Optimalisering: forbedringsrunde {pass_index}/{total_passes} ga ingen forbedring")
            break
        report_progress(f"[plan] Optimalisering: forbedringsrunde {pass_index}/{total_passes} ga forbedring")

    return best_schedule, best_score
