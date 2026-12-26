"""What the planning problem says about the season, read once for all checks of a candidate."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Dict, List, Mapping, Optional, Sequence

from tournament_scheduler.planning import half as planning_half
from tournament_scheduler.planning.candidate_identity import TeamIdentity, _parse_date, _team_identity
from tournament_scheduler.planning.date_policy import problem_date_exclusions
from tournament_scheduler.season.ice_time_overrides import overrides_from_problem
from tournament_scheduler.shape.guest_slots import is_guest_team


@dataclass(frozen=True)
class SeasonFacts:
    problem: Mapping[str, Any]
    window_start: Optional[date]
    window_end: Optional[date]
    #: Holidays and other days that no tournament may use, with the reason. Derived from the
    #: planning window, not taken from the planner that made the candidate, so a date is refused
    #: no matter which step moved the tournament there.
    excluded_dates: Mapping[date, str]
    banned_dates: frozenset[Optional[date]]
    excluded_host_clubs: frozenset[str]
    registered_teams: frozenset[TeamIdentity]
    #: The complete registered pool per age group. It never comes from the candidate, because a
    #: planner could then create scarcity by selecting too few teams.
    registered_count: Mapping[str, int]
    #: Host-confirmed ice time for single tournaments, which goes before the age-group default.
    ice_time_overrides: Mapping[str, int]

    def of(self, name: str) -> Mapping[str, Any]:
        """One mapping of the problem, empty when it is not given."""
        return self.problem.get(name) or {}


def read_season_facts(problem: Mapping[str, Any]) -> SeasonFacts:
    manual = problem.get("manual_adjustments") or {}
    teams = problem.get("teams", [])
    registered_count: Dict[str, int] = {}
    for team in teams:
        if team.get("age_group"):
            registered_count[team["age_group"]] = registered_count.get(team["age_group"], 0) + 1
    return SeasonFacts(
        problem=problem,
        window_start=_parse_date(problem.get("start_date")),
        window_end=_parse_date(problem.get("end_date")),
        excluded_dates=problem_date_exclusions(problem),
        banned_dates=frozenset(_parse_date(d) for d in manual.get("banned_dates", [])),
        excluded_host_clubs=frozenset(manual.get("excluded_host_clubs", [])),
        registered_teams=frozenset((t["club"], t["label"], t["age_group"]) for t in teams),
        registered_count=registered_count,
        ice_time_overrides=overrides_from_problem(problem),
    )


def season_split(
    problem: Mapping[str, Any] | None,
    tournaments: Sequence[Mapping[str, Any]],
    window: tuple[Optional[date], Optional[date]] = (None, None),
) -> Optional[date]:
    """The boundary between the two halves of the season.

    The problem decides it when it can. Otherwise it follows from the planning window, if the
    caller gives one, or from the dates of the tournaments.
    """
    if problem is not None and problem.get("christmas_split_date"):
        return _parse_date(problem["christmas_split_date"])
    if window[0] and window[1]:
        return planning_half.christmas_split_date(window[0], window[1])
    dated = [d for d in (_parse_date(t.get("date")) for t in tournaments) if d is not None]
    return planning_half.christmas_split_date(min(dated), max(dated)) if dated else None


def tournament_ids_by_team(
    tournaments: Sequence[Mapping[str, Any]], split_date: Optional[date],
) -> Dict[TeamIdentity, List[str]]:
    """The tournaments each team plays: those before Christmas first, then those after."""
    by_half: Dict[str, Dict[TeamIdentity, List[str]]] = {"before_christmas": {}, "after_christmas": {}}
    for t in tournaments:
        t_date = _parse_date(t.get("date"))
        half = planning_half.tournament_half(t_date, split_date) if t_date is not None else None
        if half not in by_half:
            continue
        for team in t.get("teams", []):
            if not is_guest_team(team):
                by_half[half].setdefault(_team_identity(team), []).append(str(t.get("id", "?")))
    before, after = by_half["before_christmas"], by_half["after_christmas"]
    return {team: before.get(team, []) + after.get(team, []) for team in before.keys() | after.keys()}
