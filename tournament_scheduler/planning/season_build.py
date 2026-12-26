"""The steps of one season build, in order."""

from __future__ import annotations

from datetime import datetime
from time import perf_counter
from typing import TYPE_CHECKING

from tournament_scheduler.hosting.cross_age_repair_apply import attempt_cross_age_repairs
from tournament_scheduler.hosting.same_age_repair_apply import attempt_same_age_repairs
from tournament_scheduler.models import SeasonPlan
from tournament_scheduler.planning import date_schedule_builders, plan_findings, plan_metrics
from tournament_scheduler.planning.planning_run import PlanningRun
from tournament_scheduler.planning.roster_size import relocate_scheduled_slots_for_planner
from tournament_scheduler.planning.tournament_building import build_tournaments
from tournament_scheduler.repair.participant_roster import attempt_underfilled_roster_repairs
from tournament_scheduler.utils.progress import report_progress

if TYPE_CHECKING:
    from tournament_scheduler.planning.season_planner import SeasonPlanner


def build_plan(planner: SeasonPlanner, start_date: datetime, end_date: datetime) -> SeasonPlan:
    """Build the first schedule for the season between two dates."""
    timings = planner._baseline_timings = {}
    build_started = perf_counter()
    planner._allocated_tournament_ids = set()
    window = (start_date.date(), end_date.date())

    report_progress("[plan] Henter tilgjengelige datoer...")
    free_dates = sorted(planner.scheduler.find_available_dates(start_date, end_date).available_dates)
    report_progress(f"[plan] Fant {len(free_dates)} fridager i vinduet {window[0]}–{window[1]}")
    timings["free_date_discovery"] = round(perf_counter() - build_started, 6)

    plan = SeasonPlan(tournaments=[], start_date=window[0], end_date=window[1])
    age_groups = planner.roster.age_groups()
    if not age_groups:
        report_progress("[plan] Ingen aldersgrupper i rosteren — returnerer tom plan.")
        timings["total_seconds"] = round(perf_counter() - build_started, 6)
        return plan
    planner._rng.shuffle(age_groups)
    report_progress(f"[plan] Aldergrupper: {', '.join(age_groups)}")

    planner._hosting_days_by_club_month = {}
    target_counts = {age_group: planner._target_tournaments_for_age_group(age_group) for age_group in age_groups}
    report_progress(f"[plan] Mål per aldersgruppe: {', '.join(f'{ag}={target_counts[ag]}' for ag in age_groups)}")

    # The date schedule and the participant selection below must agree on
    # the same New Year boundary.
    started = perf_counter()
    split_date = planner._christmas_split_date(*window)
    has_split_targets = planner._has_split_tournament_targets()
    timings["half_target_derivation"] = round(perf_counter() - started, 6)

    scheduled = date_schedule_builders.choose_date_schedule(planner, age_groups, free_dates, *window, target_counts)
    planner._reset_counters()
    scheduled.sort(key=lambda item: (item[0], item[1]))

    run = PlanningRun(planner, plan, scheduled, free_dates, split_date, has_split_targets)
    # A date with more parallel tournaments than its age group has teams
    # for is impossible for that date only, so the excess moves to another
    # legal date before any host or start time is assigned.
    run.scheduled, relocations = relocate_scheduled_slots_for_planner(
        planner, scheduled, free_dates, run.period_for_date
    )
    started = perf_counter()
    plan.same_date_capacity_evidence = build_tournaments(run, relocations)
    timings["tournament_building_loop"] = round(perf_counter() - started, 6)

    # Fill short rosters first, so one missing team does not trigger a
    # season-wide reshuffle. Then settle missing hosting: within the same
    # age group (no roster change needed), and only then across age groups.
    plan.targeted_roster_repairs = attempt_underfilled_roster_repairs(
        planner, plan, split_date=split_date, has_split_targets=has_split_targets
    )
    plan.same_age_hosting_repairs = attempt_same_age_repairs(planner, plan)
    plan.cross_age_hosting_repairs = attempt_cross_age_repairs(planner, plan)

    expected_per_month = planner._expected_monthly_load(*window, len(run.scheduled))
    skipped_age_groups = {entry["age_group"] for entry in plan.skipped_age_groups}
    plan_metrics.measure_plan(planner, plan, expected_per_month)
    plan_metrics.measure_game_counts(planner, plan, skipped_age_groups)
    started = perf_counter()
    plan_metrics.scan_warnings(planner, plan, expected_per_month, free_dates)
    timings["warning_report_scans"] = round(perf_counter() - started, 6)
    planner._collisions = run.collisions
    if run.collisions:
        plan.arena_counts["_age_group_overlap_collisions"] = len(run.collisions)

    plan.unresolved_hosting_obligations = plan_findings.find_unresolved_hosting(planner, plan, skipped_age_groups)
    planner._unresolved_hosting_obligations = plan.unresolved_hosting_obligations
    plan.unresolved_tournament_placements = planner._unresolved_tournament_placements
    plan.unresolved_external_conflicts = plan_findings.find_external_conflicts(planner, plan)
    planner._unresolved_external_conflicts = plan.unresolved_external_conflicts
    planner._compute_participation_shortfalls_and_fairness(plan, skipped_age_groups)
    timings["total_seconds"] = round(perf_counter() - build_started, 6)
    return plan
