"""Turn a date schedule into tournaments: roster, host, start time and games."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Sequence, Set, Tuple

from tournament_scheduler.booking.calendar_availability import host_confirmation_from_evidence
from tournament_scheduler.models import Team, Tournament
from tournament_scheduler.placement.findings import UNPLACED_PLACEMENT_CATEGORY
from tournament_scheduler.planning.arena_day_sequence import DEFAULT_TOURNAMENT_START_TIME
from tournament_scheduler.planning.planner_warnings import _club_calendar_available
from tournament_scheduler.planning.planning_run import PlanningRun
from tournament_scheduler.planning.roster_size import compute_rebalanced_roster_sizes
from tournament_scheduler.planning.tournament_placement import RosterAttempt, TournamentPlacement
from tournament_scheduler.utils.progress import report_progress

if TYPE_CHECKING:
    from tournament_scheduler.planning.season_planner import SeasonPlanner

MIN_TEAMS_PER_TOURNAMENT = 3


class _PlannedRosterSizes:
    """Hands out the balanced roster size planned for each tournament.

    Always filling to capacity can strand a later tournament below the
    minimum even when the total demand packs perfectly. Parallel tournaments
    on one date can also need more teams than the age group has, so sizes are
    balanced per date up front and demand that does not fit moves to a later
    date with room.
    """

    def __init__(self, sizes: Dict[Tuple[str, Optional[str]], Dict[date, List[int]]]) -> None:
        self._sizes = sizes
        self._used: Dict[Tuple[str, Optional[str], date], int] = {}

    def next(self, age_group: str, period: Optional[str], tournament_date: date) -> Optional[int]:
        sizes = self._sizes.get((age_group, period), {}).get(tournament_date, [])
        key = (age_group, period, tournament_date)
        index = self._used.get(key, 0)
        self._used[key] = index + 1
        return sizes[index] if index < len(sizes) else None


def build_tournaments(run: PlanningRun, relocation_evidence: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Fill ``run.plan`` and return the same-date capacity evidence."""
    planner = run.planner
    report_progress("[plan] Fordeler verter og tidspunkter (kan ta litt tid)...")
    host_assignments = planner._assign_hosts(run.scheduled)
    report_progress(f"[plan] Verter fordelt ({len(host_assignments)}/{len(run.scheduled)})")
    planner._fallback_host_substitutions = []
    run.prepare_hosting()
    report_progress("[plan] Bygger turneringer, verter og kamper...")

    sizes, same_date_capacity_evidence = compute_rebalanced_roster_sizes(
        planner, run.scheduled, run.period_for_date, relocation_evidence
    )
    roster_sizes = _PlannedRosterSizes(sizes)
    for index, ((tournament_date, age_group), host) in enumerate(zip(run.scheduled, host_assignments), start=1):
        if index == 1 or index % 10 == 0:
            report_progress(f"[plan] Ferdigstiller turnering {index}/{len(run.scheduled)} ({age_group} {tournament_date})")
        _build_tournament(run, tournament_date, age_group, host, roster_sizes)
    return same_date_capacity_evidence


def _build_tournament(
    run: PlanningRun, tournament_date: date, age_group: str, original_host: str, roster_sizes: _PlannedRosterSizes
) -> None:
    planner = run.planner
    planner._record_month(tournament_date)
    collision = planner._check_overlap_collision(tournament_date, age_group, run.scheduled_age_groups_by_date)
    if collision:
        run.collisions.append((tournament_date, age_group, collision))
    run.scheduled_age_groups_by_date.setdefault(tournament_date, []).append(age_group)

    period = run.period_for_date(tournament_date)
    already_used_today = run.teams_used_by_date.get((tournament_date, age_group))
    placement = TournamentPlacement(
        run=run,
        age_group=age_group,
        tournament_date=tournament_date,
        period=period,
        original_host=original_host,
        planned_roster_size=roster_sizes.next(age_group, period, tournament_date),
        already_used_today=already_used_today,
    )
    participants = planner._select_participants(
        age_group,
        period,
        exclude_team_keys=already_used_today,
        planned_roster_size=placement.planned_roster_size,
        hosting_priority_clubs={original_host},
    )
    if len(participants) < MIN_TEAMS_PER_TOURNAMENT:
        _record_too_few_teams(run, age_group, participants, already_used_today)
        return

    attempt = placement.attempt(participants)
    if not attempt.candidate_hosts:
        # Participants always give at least one host in practice, but never
        # invent one here: this is a planning obligation, not a tournament.
        run.record_unplaced(
            {**_unplaced_entry(placement, attempt), "search_attempted": False, "reason": "no_participant_host_slot"},
            tournament_date=tournament_date,
            age_group=age_group,
        )
        return

    attempt, slot = placement.find(attempt)
    if slot is not None:
        host_club, start_time, _slot_end = slot
    elif placement.search_active:
        # A real search found no legal, free slot. Do not invent a host, bend
        # the roster to fit one or create a fake tournament, and skip every
        # commit below so this cannot count as hosted, played or reserved.
        run.record_unplaced(
            {**_unplaced_entry(placement, attempt), **_search_evidence(placement)},
            tournament_date=placement.tournament_date,
            age_group=age_group,
        )
        return
    else:
        # No calendar or reservation data to search at all: use the best
        # participant-derived host with a default start time.
        host_club, start_time = placement.search_host(attempt), DEFAULT_TOURNAMENT_START_TIME
    _commit(placement, attempt, host_club, start_time)


def _record_too_few_teams(
    run: PlanningRun, age_group: str, participants: Sequence[Team], already_used_today: Optional[Set[str]]
) -> None:
    # A parallel tournament that runs out of teams because they already play
    # today is expected. Only the first tournament of the day running short
    # means the age group itself is too small, and callers leave skipped age
    # groups out of every per-team warning.
    if already_used_today:
        return
    run.plan.skipped_age_groups.append(
        {
            "age_group": age_group,
            "team_count": len(participants),
            "reason": f"Kun {len(participants)} lag konfigurert; minimum er {MIN_TEAMS_PER_TOURNAMENT}",
        }
    )


def _unplaced_entry(placement: TournamentPlacement, attempt: RosterAttempt) -> Dict[str, Any]:
    return {
        "age_group": placement.age_group,
        "date": placement.tournament_date.isoformat(),
        "period": placement.period,
        "candidate_hosts": list(attempt.candidate_hosts),
        "participant_clubs": sorted({t.club for t in attempt.participants}),
        "participant_teams": [
            {"club": t.club, "label": t.label, "age_group": t.age_group} for t in attempt.participants
        ],
        "participant_team_count": len(attempt.participants),
        **attempt.duration_evidence,
        "category": UNPLACED_PLACEMENT_CATEGORY,
    }


def _search_evidence(placement: TournamentPlacement) -> Dict[str, Any]:
    return {
        "search_attempted": True,
        # Tells "no alternative roster existed" apart from "the alternative
        # rosters failed too".
        "alternate_roster_attempted": placement.alternate_rosters_tried > 0,
        "alternate_rosters_tried": placement.alternate_rosters_tried,
        "same_host_dates_checked": placement.same_host_dates_checked,
        "same_host_date_repair_applied": placement.same_host_date_repair_applied,
        "responsible_host": placement.original_host,
        "search_hosts_tried": list(placement.hosts_tried),
        # The bounded set of repairs was walked to the end without a verified
        # placement; this does not claim an exhaustive search.
        "bounded_repair_exhausted": True,
        "reason": "no_participant_host_slot",
    }


def _commit(placement: TournamentPlacement, attempt: RosterAttempt, host_club: str, start_time: str) -> None:
    """Record the tournament once, against the roster that is actually used."""
    run, planner = placement.run, placement.run.planner
    age_group, tournament_date = placement.age_group, placement.tournament_date
    run.teams_used_by_date.setdefault((tournament_date, age_group), set()).update(
        planner._team_key(team) for team in attempt.participants
    )
    planner._record_grouping(attempt.participants, placement.period, games=attempt.games)
    if host_club != placement.original_host:
        planner._fallback_host_substitutions.append((tournament_date, age_group, placement.original_host, host_club))
    planner._record_opponent_history(attempt.games)

    # A slot found by displacing something the host can move (such as open
    # ice) is a legitimate candidate but not free ice, so the tournament
    # carries what the host must confirm.
    requires_host_confirmation, host_confirmation_reason = host_confirmation_from_evidence(placement.slot_evidence)
    weight = planner.preferanse_vekt_by_age_group.get(age_group, 0.0)
    tournament = Tournament(
        id=planner.allocate_tournament_id(),
        date=tournament_date,
        arena=planner.club_arenas.get(host_club, host_club),
        age_group=age_group,
        teams=attempt.participants,
        games=attempt.games,
        host_club=host_club,
        start_time=start_time,
        preferanse_vekt=weight,
        scoring_weight_term=weight
        + sum(p.vekt for p in planner.date_preferences if p.fra <= tournament_date <= p.til),
        manual_booking_reason=_manual_booking_reason(planner, host_club),
        requires_host_confirmation=requires_host_confirmation,
        host_confirmation_reason=host_confirmation_reason,
    )
    run.plan.tournaments.append(tournament)
    reservation = planner._reservation_event_for_tournament(tournament)
    if reservation is not None:
        run.reserved_events_by_club.setdefault(host_club, []).append(reservation)
    month_key = (tournament_date.year, tournament_date.month)
    planner._hosting_days_by_club_month.setdefault((host_club, month_key), set()).add(tournament_date)
    host_counts = run.host_counts_by_age.setdefault(age_group, {})
    host_counts[host_club] = host_counts.get(host_club, 0) + 1


def _manual_booking_reason(planner: SeasonPlanner, host_club: str) -> Optional[str]:
    """Why the club must book this ice by hand, or ``None`` when it was checked.

    A club without calendar data can still host its fair share, but its start
    time is only a placeholder. A "known" status is the authoritative evidence
    that the calendar was read, even when it holds no events; event presence
    only decides when no status was tracked at all.
    """
    if planner.club_calendar_status:
        parts = [part.strip() for part in host_club.split("/") if part.strip()] or [host_club]
        verified = any(planner.club_calendar_status.get(part) == "known" for part in parts)
    else:
        verified = _club_calendar_available(host_club, planner.available_calendar_clubs)
    if verified:
        return None
    return f"Kalender utilgjengelig for {host_club} — istid må bookes/verifiseres manuelt."
