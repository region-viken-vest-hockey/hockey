"""Mutable per-tournament slots a Stage 3 local search works on."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

from tournament_scheduler.hosting.representation import clubs_represent_same_club
from tournament_scheduler.models import Team
from tournament_scheduler.planning.contract import _parse_date, _team_identity
from tournament_scheduler.shape.game_generation import generate_tournament_games
from tournament_scheduler.shape.occupancy import required_ice_minutes

TeamIdentity = Tuple[str, str, str]


@dataclass
class SearchSlot:
    """Mutable per-tournament view used during the search."""

    tournament: Dict[str, Any]
    date: date
    age_group: str
    host_club: Optional[str]
    parallel_games: int
    rounds_per_tournament: Optional[int] = None
    arena: Optional[str] = None
    team_ids: List[TeamIdentity] = field(default_factory=list)
    start_time: Optional[str] = None
    duration_minutes: int = 0
    changed: bool = False
    date_changed: bool = False
    host_changed: bool = False
    start_time_changed: bool = False


def _infer_parallel_games(tournament: Dict[str, Any], problem: Optional[Dict[str, Any]]) -> int:
    if problem:
        pg = (problem.get("parallel_games") or {}).get(tournament.get("age_group"))
        if isinstance(pg, int) and pg > 0:
            return pg
    games = tournament.get("games") or []
    if games:
        return max(g.get("parallel_slot", 0) for g in games) + 1
    return 1


def _infer_rounds_per_tournament(tournament: Dict[str, Any], problem: Optional[Dict[str, Any]]) -> Optional[int]:
    if not problem:
        return None
    rounds = (problem.get("rounds_per_tournament") or {}).get(tournament.get("age_group"))
    return rounds if isinstance(rounds, int) and rounds > 0 else None


def _infer_duration_minutes(tournament: Dict[str, Any], problem: Optional[Dict[str, Any]]) -> int:
    if not problem:
        return 0
    ice_time = (problem.get("ice_time_minutes") or problem.get("round_length_minutes") or {}).get(tournament.get("age_group"))
    if not isinstance(ice_time, int) or ice_time <= 0:
        return 0
    games = tournament.get("games") or []
    max_round = max((g.get("round_number", 0) for g in games), default=0)
    if max_round <= 0:
        return 0
    return required_ice_minutes(ice_time, max_round)


def build_slots(
    candidate: Dict[str, Any], problem: Optional[Dict[str, Any]]
) -> Tuple[List[SearchSlot], List[Dict[str, Any]]]:
    """Split a candidate's tournaments into optimizable slots vs. untouched (cancelled) ones."""
    slots: List[SearchSlot] = []
    untouched: List[Dict[str, Any]] = []
    for tournament in candidate.get("tournaments", []):
        if tournament.get("cancelled"):
            untouched.append(tournament)
            continue
        t_date = _parse_date(tournament.get("date"))
        if t_date is None:
            untouched.append(tournament)
            continue
        slots.append(
            SearchSlot(
                tournament=tournament,
                date=t_date,
                age_group=tournament.get("age_group", ""),
                host_club=tournament.get("host_club"),
                parallel_games=_infer_parallel_games(tournament, problem),
                rounds_per_tournament=_infer_rounds_per_tournament(tournament, problem),
                arena=tournament.get("arena"),
                team_ids=[_team_identity(t) for t in tournament.get("teams", [])],
                start_time=tournament.get("start_time"),
                duration_minutes=_infer_duration_minutes(tournament, problem),
            )
        )
    return slots, untouched


def normalize_optional(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value)
    return text or None


def rebuild_tournament(slot: SearchSlot) -> Dict[str, Any]:
    """Regenerate a slot's ``teams``/``games``/``date``/``host_club``/
    ``arena``/``start_time`` from search state."""
    tournament = dict(slot.tournament)
    if slot.date_changed:
        tournament["date"] = slot.date.isoformat()
    if slot.start_time_changed:
        tournament["start_time"] = slot.start_time
    if slot.host_changed:
        tournament["host_club"] = slot.host_club
        if slot.arena:
            tournament["arena"] = slot.arena

    if not (slot.changed or slot.host_changed):
        return tournament

    teams = [Team(club=club, label=label, age_group=age_group) for club, label, age_group in slot.team_ids]
    if slot.host_club:
        host_teams = [t for t in teams if clubs_represent_same_club(t.club, slot.host_club)]
        other_teams = [t for t in teams if t not in host_teams]
        if host_teams:
            teams = host_teams + other_teams

    games = generate_tournament_games(
        teams,
        slot.parallel_games,
        slot.rounds_per_tournament,
    )

    tournament["teams"] = [
        {"club": t.club, "label": t.label, "age_group": t.age_group} for t in teams
    ]
    tournament["games"] = [
        {
            "home": g.home.label,
            "away": g.away.label,
            "parallel_slot": g.parallel_slot,
            "round_number": g.round_number,
        }
        for g in games
    ]
    return tournament
