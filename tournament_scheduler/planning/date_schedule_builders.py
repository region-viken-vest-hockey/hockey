"""Date schedules for a season: greedy, optimized, and split at New Year."""

from __future__ import annotations

from datetime import date, timedelta
from time import perf_counter
from typing import TYPE_CHECKING, Callable, Dict, List, Sequence, Tuple

from tournament_scheduler.models import overlapping_age_groups
from tournament_scheduler.planning.planner_counters import reset_search_counters
from tournament_scheduler.utils.progress import report_progress

if TYPE_CHECKING:
    from tournament_scheduler.planning.season_planner import SeasonPlanner


def build_greedy_date_schedule(
    planner: SeasonPlanner,
    age_groups: Sequence[str],
    free_dates: Sequence[date],
    window_start: date,
    window_end: date,
    target_counts: Dict[str, int],
) -> Tuple[List[Tuple[date, str]], float]:
    """Build the existing per-age-group greedy date list on temporary state."""
    saved_month_counts = planner._month_counts
    saved_hosting_days = planner._hosting_days_by_club_month
    try:
        planner._month_counts = {}
        planner._hosting_days_by_club_month = {}
        scheduled: List[Tuple[date, str]] = []
        planned_age_groups_by_date: Dict[date, List[str]] = {}
        predicted_host_total: Dict[str, int] = {club: 0 for club in planner.club_arenas}
        total_score = 0.0

        for age_group in age_groups:
            target_count = target_counts.get(age_group, 0)
            if target_count <= 0:
                continue

            bucket_score = planner._expected_monthly_load(window_start, window_end, target_count)
            bucket_span = (window_end - window_start).days / target_count if target_count else 0.0
            chosen_dates = planner._pick_spread_dates(
                free_dates,
                window_start,
                window_end,
                [age_group],
                planned_age_groups_by_date,
                target_count=target_count,
            )
            for slot_index, tournament_date in enumerate(chosen_dates):
                bucket_center = window_start + timedelta(days=int((slot_index + 0.5) * bucket_span))
                half_span_days = max(1.0, bucket_span / 2)
                predicted_participants = planner._select_participants(age_group)
                spread_penalty = abs((tournament_date - bucket_center).days) / half_span_days
                diversity_penalty = planner._score_candidate_date(
                    tournament_date,
                    age_group,
                    predicted_participants,
                    bucket_score,
                    tournament_weight=planner.preferanse_vekt_by_age_group.get(age_group, 0.0),
                )
                same_day_penalty = len(planned_age_groups_by_date.get(tournament_date, [])) * 50.0
                overlap_penalty = 0.0
                for existing in planned_age_groups_by_date.get(tournament_date, []):
                    if (
                        age_group in overlapping_age_groups(existing)
                        or existing in overlapping_age_groups(age_group)
                    ):
                        overlap_penalty += 100.0
                total_score += spread_penalty + diversity_penalty + same_day_penalty + overlap_penalty
                scheduled.append((tournament_date, age_group))
                planned_age_groups_by_date.setdefault(tournament_date, []).append(age_group)
                planner._record_month(tournament_date)
                if predicted_host_total:
                    predicted_host = min(predicted_host_total, key=predicted_host_total.__getitem__)
                    month_key = (tournament_date.year, tournament_date.month)
                    club_month_key = (predicted_host, month_key)
                    planner._hosting_days_by_club_month.setdefault(club_month_key, set()).add(tournament_date)
                    predicted_host_total[predicted_host] += 1

        return sorted(scheduled, key=lambda item: (item[0], item[1])), total_score
    finally:
        planner._month_counts = saved_month_counts
        planner._hosting_days_by_club_month = saved_hosting_days


def build_split_date_schedule(
    planner: SeasonPlanner,
    age_groups: Sequence[str],
    free_dates: Sequence[date],
    window_start: date,
    window_end: date,
    target_counts: Dict[str, int],
) -> List[Tuple[date, str]]:
    """Run the season-wide optimized search once per half."""
    split_date = planner._christmas_split_date(window_start, window_end)
    if split_date is None:
        optimized, _ = planner._build_global_date_schedule(
            age_groups, free_dates, window_start, window_end, target_counts
        )
        return optimized

    def build_half(dates: List[date], start: date, end: date, counts: Dict[str, int]) -> List[Tuple[date, str]]:
        scheduled, _ = planner._build_global_date_schedule(
            age_groups, dates, start, end, counts, continue_from_current_state=True
        )
        return scheduled

    schedule = _build_halves(planner, age_groups, free_dates, window_start, split_date, window_end, build_half)
    planner._baseline_timings["legacy_global_optimization_and_repair"] = True
    return schedule


def build_split_greedy_date_schedule(
    planner: SeasonPlanner,
    age_groups: Sequence[str],
    free_dates: Sequence[date],
    window_start: date,
    window_end: date,
    target_counts: Dict[str, int],
) -> List[Tuple[date, str]]:
    """Run the greedy builder once per half.

    The canonical ``cheap_baseline`` path only needs a cheap, deterministic
    *feasible* skeleton to seed the generic Stage 3 optimizer, so it must not
    pay for the season-wide search or its repair pass. Half-aware participant
    eligibility comes from the tournament-building loop, independently of
    which builder produced the dates.
    """
    split_date = planner._christmas_split_date(window_start, window_end)
    if split_date is None:
        scheduled, _ = planner._build_greedy_date_schedule(
            age_groups, free_dates, window_start, window_end, target_counts
        )
        return scheduled

    def build_half(dates: List[date], start: date, end: date, counts: Dict[str, int]) -> List[Tuple[date, str]]:
        scheduled, _ = planner._build_greedy_date_schedule(age_groups, dates, start, end, counts)
        return scheduled

    schedule = _build_halves(planner, age_groups, free_dates, window_start, split_date, window_end, build_half)
    planner._baseline_timings["legacy_global_optimization_and_repair"] = False
    return schedule


def _build_halves(
    planner: SeasonPlanner,
    age_groups: Sequence[str],
    free_dates: Sequence[date],
    window_start: date,
    split_date: date,
    window_end: date,
    build_half: Callable[[List[date], date, date, Dict[str, int]], List[Tuple[date, str]]],
) -> List[Tuple[date, str]]:
    """Schedule each half from its own dates and volume, sharing the counters."""
    before_counts, after_counts = planner._split_tournament_counts_for_age_groups(age_groups, free_dates, split_date)
    reset_search_counters(planner)
    halves = (
        ("half_1", [d for d in free_dates if d < split_date], window_start, split_date - timedelta(days=1), before_counts),
        ("half_2", [d for d in free_dates if d >= split_date], split_date, window_end, after_counts),
    )
    schedule: List[Tuple[date, str]] = []
    for name, dates, start, end, counts in halves:
        started = perf_counter()
        schedule += build_half(dates, start, end, counts)
        planner._baseline_timings[f"{name}_date_schedule"] = round(perf_counter() - started, 6)
    return sorted(schedule, key=lambda item: (item[0], item[1]))


def choose_date_schedule(
    planner: SeasonPlanner,
    age_groups: Sequence[str],
    free_dates: Sequence[date],
    window_start: date,
    window_end: date,
    target_counts: Dict[str, int],
) -> List[Tuple[date, str]]:
    """Build the date schedule the season's configuration asks for.

    ``cheap_baseline`` always means greedy: the generic Stage 3 optimizer
    searches the result anyway, so a second, season-wide optimized schedule
    would be redundant work.
    """
    timings = planner._baseline_timings
    args = (age_groups, free_dates, window_start, window_end, target_counts)
    split = (
        planner._has_split_tournament_targets()
        and planner._christmas_split_date(window_start, window_end) is not None
    )
    if split and planner.cheap_baseline:
        report_progress("[plan] Bruker delt før/etter-jul-planlegging (cheap_baseline)...")
        started = perf_counter()
        scheduled = planner._build_split_greedy_date_schedule(*args)
        timings["date_schedule_construction"] = round(perf_counter() - started, 6)
        report_progress(f"[plan] Delt grov dato-plan klar ({len(scheduled)} turneringer)")
        return scheduled
    if split:
        report_progress("[plan] Bruker delt før/etter-jul-planlegging...")
        started = perf_counter()
        scheduled = planner._build_split_date_schedule(*args)
        timings["date_schedule_construction"] = round(perf_counter() - started, 6)
        report_progress(f"[plan] Delt dato-plan klar ({len(scheduled)} turneringer)")
        return scheduled

    report_progress(f"[plan] Bygger grov dato-plan{' (cheap_baseline)' if planner.cheap_baseline else ''}...")
    started = perf_counter()
    greedy, _ = planner._build_greedy_date_schedule(*args)
    timings["date_schedule_construction"] = round(perf_counter() - started, 6)
    if planner.cheap_baseline:
        timings["legacy_global_optimization_and_repair"] = False
        report_progress(f"[plan] Grov dato-plan klar ({len(greedy)} turneringer)")
        return greedy

    report_progress(f"[plan] Grov dato-plan klar ({len(greedy)} turneringer)")
    report_progress("[plan] Bygger sesong-optimalisert dato-plan...")
    started = perf_counter()
    optimized, _ = planner._build_global_date_schedule(*args)
    timings["legacy_global_optimization_and_repair"] = round(perf_counter() - started, 6)
    report_progress(f"[plan] Optimalisert dato-plan klar ({len(optimized)} turneringer)")
    report_progress("[plan] Optimalisering: ferdig — kjører finjustering og forbedringsanalyse...")
    greedy_score = planner._score_date_schedule(greedy, window_start, window_end)
    optimized_score = planner._score_date_schedule(optimized, window_start, window_end)
    use_optimized = optimized_score <= greedy_score
    report_progress(
        f"[plan] Valgte {'optimalisert' if use_optimized else 'grov'} plan (score {optimized_score:.1f} vs {greedy_score:.1f})",
    )
    return optimized if use_optimized else greedy
