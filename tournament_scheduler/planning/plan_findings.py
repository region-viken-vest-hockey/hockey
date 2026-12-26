"""Work a finished plan leaves for people: hosting gaps and calendar clashes.

Neither finding rejects the plan. They are surfaced for manual placement.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, List, Set

from tournament_scheduler.booking.arena_conflicts import tournament_interval
from tournament_scheduler.hosting.coverage import hosting_coverage_matrix
from tournament_scheduler.hosting.cross_age_repair import candidate_reallocation_slots, club_hosting_evidence
from tournament_scheduler.hosting.same_age_repair import same_age_reallocation_candidates
from tournament_scheduler.models import SeasonPlan
from tournament_scheduler.planning.contract import external_calendar_conflict

if TYPE_CHECKING:
    from tournament_scheduler.planning.season_planner import SeasonPlanner


def find_unresolved_hosting(
    planner: SeasonPlanner, plan: SeasonPlan, skipped_age_groups: Set[str]
) -> List[Dict[str, Any]]:
    """Clubs that ended up hosting nothing in an age group they play in.

    Measured on the final plan, after host substitutions and after both the
    same-age and the cross-age repair. A club left without a tournament is an
    unresolved obligation; it is never treated as covered because another club
    hosted instead.
    """
    teams = [
        {"club": team.club, "age_group": team.age_group}
        for team in planner.hosting_pool_teams()
        if team.age_group not in skipped_age_groups
    ]
    tournaments = [
        {
            "id": t.id,
            "date": t.date.isoformat(),
            "arena": t.arena,
            "host_club": t.host_club,
            "age_group": t.age_group,
            "cancelled": t.cancelled,
            "teams": [{"club": team.club} for team in t.teams],
        }
        for t in plan.tournaments
    ]
    substituted_away = {
        (age_group, original_host)
        for _date, age_group, original_host, _final_host in planner.fallback_host_substitutions
    }
    evidence = club_hosting_evidence(teams, tournaments)
    team_counts = {(row["club"], row["age_group"]): row.get("registered_team_count", 0) for row in evidence}
    unresolved: List[Dict[str, Any]] = []
    for row in hosting_coverage_matrix(teams, tournaments):
        if not row["unresolved"]:
            continue
        club, age_group = row["club"], row["age_group"]
        if (age_group, club) in substituted_away:
            reason = (
                f"Ingen ledig arenatid ble funnet for {club} som vertskap i {age_group} "
                "denne sesongen -- vertskapet ble overført til en annen klubb hver gang."
            )
        else:
            reason = (
                f"{club} har lag i {age_group}, men fikk ikke tildelt vertskap for noen "
                "turnering i denne aldersgruppen denne sesongen."
            )
        unresolved.append(
            {
                "club": club,
                "age_group": age_group,
                "reason": reason,
                "category": "manual_hosting_obligation",
                # Shows at once whether the club has a team to send at all.
                "registered_team_count": team_counts.get((club, age_group), 0),
                # Any candidate listed here was already rejected by a repair
                # pass as infeasible; it is kept so people can see it.
                "same_age_reallocation_candidates": same_age_reallocation_candidates(club, age_group, tournaments),
                "candidate_reallocation_slots": candidate_reallocation_slots(club, age_group, tournaments, evidence),
            }
        )
    return unresolved


def find_external_conflicts(planner: SeasonPlanner, plan: SeasonPlan) -> List[Dict[str, str]]:
    """Tournaments that overlap a known booking in the host's own calendar.

    Tournaments already marked for manual booking have no verified calendar to
    compare with and are left out.
    """
    if not planner.club_busy_intervals:
        return []
    conflicts: List[Dict[str, str]] = []
    for tournament in plan.tournaments:
        if tournament.cancelled or tournament.manual_booking_reason:
            continue
        interval = tournament_interval(tournament, planner.ice_time_for_age_group)
        if interval is None or not interval.host_club:
            continue
        if external_calendar_conflict(
            planner.club_busy_intervals,
            interval.host_club,
            interval.start.date(),
            interval.start.strftime("%H:%M"),
            int((interval.end - interval.start).total_seconds() // 60),
        ):
            conflicts.append(
                {
                    "tournament_id": tournament.id,
                    "host_club": interval.host_club,
                    "age_group": tournament.age_group,
                    "date": tournament.date.isoformat(),
                    "reason": (
                        f"Turnering {tournament.id} hos {interval.host_club} "
                        f"({interval.interval_label}) overlapper en kjent ekstern kalenderbooking."
                    ),
                    "category": "manual_external_conflict",
                }
            )
    return conflicts
