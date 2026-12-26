"""Start times and ice reservations for tournaments sharing an arena day."""

from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING, Dict, List, Optional, Tuple

from tournament_scheduler.models import CalendarEvent, SeasonPlan, Tournament
from tournament_scheduler.shape.occupancy import tournament_required_ice_minutes

if TYPE_CHECKING:
    from tournament_scheduler.planning.season_planner import SeasonPlanner

DEFAULT_TOURNAMENT_START_TIME = "10:00"
ARENA_DAY_SEQUENCE_BUFFER_MINUTES = 5


def reservation_event_for_tournament(planner: SeasonPlanner, tournament: Tournament) -> Optional[CalendarEvent]:
    if not tournament.games or not tournament.start_time:
        return None
    try:
        hour, minute = (int(part) for part in tournament.start_time.split(":", 1))
        start_at = datetime.combine(tournament.date, datetime.min.time()).replace(hour=hour, minute=minute)
    except (TypeError, ValueError):
        return None
    duration_minutes = tournament_required_ice_minutes(tournament, planner.ice_time_for_age_group)
    if duration_minutes <= 0:
        return None
    return CalendarEvent(
        date=tournament.date.strftime("%d.%m.%Y"),
        name=f"Planlagt turnering {tournament.id} {tournament.age_group}",
        datetime=start_at,
        duration_hours=duration_minutes / 60.0,
        location=tournament.arena,
    )


def sequence_same_arena_day_start_times(planner: SeasonPlanner, plan: SeasonPlan) -> List[Dict[str, str]]:
    groups: Dict[Tuple[date, str], List[Tournament]] = {}
    sequence_failures: List[Dict[str, str]] = []
    for tournament in plan.tournaments:
        if tournament.cancelled or "må plasseres manuelt" in (tournament.manual_booking_reason or ""):
            continue
        groups.setdefault((tournament.date, tournament.arena), []).append(tournament)

    # Hard limit: tournaments must start between 10:00 and 16:00.
    _LATEST_START_MINUTES = 16 * 60  # 16:00
    _EARLIEST_START_MINUTES = 10 * 60  # 10:00

    for (_tournament_date, _arena), tournaments in groups.items():
        if len(tournaments) < 2:
            continue

        ordered = sorted(
            tournaments,
            key=lambda t: (t.start_time or DEFAULT_TOURNAMENT_START_TIME, t.age_group, t.id),
        )
        cursor_minutes: Optional[int] = None
        for tournament in ordered:
            start_time = tournament.start_time or DEFAULT_TOURNAMENT_START_TIME
            try:
                requested = datetime.strptime(start_time, "%H:%M")
                requested_minutes = requested.hour * 60 + requested.minute
            except ValueError:
                requested_minutes = _EARLIEST_START_MINUTES

            if cursor_minutes is None:
                cursor_minutes = requested_minutes
            else:
                cursor_minutes = max(cursor_minutes, requested_minutes)

            if cursor_minutes > _LATEST_START_MINUTES:
                overflow_time = f"{cursor_minutes // 60:02d}:{cursor_minutes % 60:02d}"
                sequence_failures.append(
                    {
                        "date": tournament.date.isoformat(),
                        "arena": tournament.arena,
                        "tournament_id": tournament.id,
                        "age_group": tournament.age_group,
                        "interval": f"{tournament.date.isoformat()} {overflow_time}",
                        "conflicting_tournament_id": "sequence_overflow",
                        "conflicting_age_group": tournament.age_group,
                        "conflicting_interval": "seneste gyldige start er 16:00",
                        "message": (
                            f"Arena conflict {tournament.arena} {tournament.date.isoformat()}: "
                            f"{tournament.id} ({tournament.age_group}) måtte starte {overflow_time}, "
                            "etter seneste gyldige start 16:00."
                        ),
                    }
                )

            tournament.start_time = f"{cursor_minutes // 60:02d}:{cursor_minutes % 60:02d}"

            duration_minutes = tournament_required_ice_minutes(tournament, planner.ice_time_for_age_group)
            cursor_minutes += duration_minutes + ARENA_DAY_SEQUENCE_BUFFER_MINUTES

    return sequence_failures
