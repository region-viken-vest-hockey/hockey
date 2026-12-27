"""The question of where extra tournaments could go, free of any solver.

An extra tournament needs a host with free ice, a full roster of teams that can play that day,
and teams that are missing tournaments. This module collects those facts from the season as it
is. :mod:`.extra_tournaments_cpsat` chooses among them, and the canonical batch dry-run judges
the choice. A rule that is left out here can only make a proposal fail there, never pass.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any

from tournament_scheduler.hosting.representation import clubs_represent_same_club
from tournament_scheduler.participation.targets import (
    HALVES,
    LATE_ENTRY_KEY,
    SEASON_SCOPE,
    TeamIdentity,
    resolve_half_target,
    resolve_hard_max,
    split_date_for,
)
from tournament_scheduler.participation.withdrawals import (
    eligible_hosting_teams,
    team_identity,
    withdrawn_team_identities_for_tournament,
)
from tournament_scheduler.planning.half import tournament_half
from tournament_scheduler.season.request_constraints import (
    MINIMUM_GAP,
    OPPONENT_AVOIDANCE,
    RINK_CLOSED,
    TEAM_UNAVAILABLE,
)
from tournament_scheduler.shape.effective_shape import compute_effective_tournament_shape

#: Club, age group and period, as :mod:`tournament_scheduler.participation.shortages` counts them.
ShortageKey = tuple[str, str, str]
HostDay = tuple[str, date]


@dataclass(frozen=True)
class FreeIce:
    """Free ice of one host on one day, as (start, end) in minutes after midnight."""

    arena: str
    windows: tuple[tuple[int, int], ...]
    #: False when the calendar cannot show that the ice is free, so the host must be asked.
    confirmed: bool = True


@dataclass(frozen=True)
class Site:
    """One age group at one host on one day: at most one extra tournament."""

    age_group: str
    host_club: str
    arena: str
    day: date
    half: str
    minutes: int
    starts: tuple[int, ...]
    size: int
    teams: tuple[TeamIdentity, ...]
    confirmed: bool


@dataclass(frozen=True)
class ExtraTournamentProblem:
    sites: tuple[Site, ...]
    #: Missing places for each open shortage.
    shortages: Mapping[ShortageKey, int]
    #: Tournaments a team can still take in one half before it is over its target.
    room: Mapping[tuple[TeamIdentity, str], int]
    #: Tournaments a team can still take in the whole season, for teams with a hard maximum.
    hard_room: Mapping[TeamIdentity, int]
    gap_days: Mapping[TeamIdentity, int]
    apart: tuple[tuple[TeamIdentity, TeamIdentity, date, date], ...]
    #: Active tournaments in each age group, by host.
    hosted: Mapping[str, Mapping[str, int]]
    #: Registered teams in each age group, by the clubs that can host.
    host_teams: Mapping[str, Mapping[str, int]]


def build_extra_tournament_problem(
    plan: Mapping[str, Any],
    problem: Mapping[str, Any],
    *,
    shortages: Mapping[ShortageKey, int],
    free_ice: Mapping[HostDay, FreeIce],
    constraints: Iterable[Mapping[str, Any]] = (),
    gap_days: int,
    start_step: int,
    ruled_out: Collection[tuple[str, str, date, TeamIdentity]] = (),
) -> ExtraTournamentProblem:
    """Collect every place, day and team that an extra tournament for *shortages* could use.

    ``ruled_out`` names (age group, host, day, team) choices that a rule outside this model refused.
    """
    active = [t for t in plan.get("tournaments") or [] if not t.get("cancelled")]
    split = split_date_for(problem, active)
    ages = sorted({key[1] for key in shortages})
    teams = {team_identity(t): t for t in problem.get("teams") or [] if t.get("age_group") in ages}
    played = _days_played(active)
    constraints = list(constraints)
    away, gaps, apart = _requests(constraints, teams, gap_days)
    closed = [item for item in constraints if item.get("type") == RINK_CLOSED]
    sites = []
    for age_group in ages:
        for (host, day), ice in sorted(free_ice.items()):
            if any(ice.arena == rink["arena"] and rink["date_from"] <= day.isoformat() <= rink["date_to"] for rink in closed):
                continue
            half = str(tournament_half(day, split))
            if not {half, SEASON_SCOPE} & {key[2] for key in shortages if key[1] == age_group}:
                continue
            free = [
                team for team, record in sorted(teams.items())
                if team[2] == age_group and (team, day) not in away
                and (age_group, host, day, team) not in ruled_out
                and str(record.get(LATE_ENTRY_KEY) or "") <= day.isoformat()
                and all(abs((day - other).days) >= gaps[team] for other in played.get(team, ()))
            ]
            sites += _site(problem, teams, age_group, host, day, half, ice, free, start_step)
    hosts = sorted({str(club) for club in problem.get("clubs") or {}})
    return ExtraTournamentProblem(
        sites=tuple(sites),
        shortages=dict(shortages),
        room=_room(problem, teams, played, split),
        hard_room={
            team: max(0, most - len(played.get(team, ())))
            for team, record in teams.items() if (most := resolve_hard_max(team, problem, team=record)) is not None
        },
        gap_days=gaps,
        apart=apart,
        hosted={age: dict(Counter(str(t.get("host_club")) for t in active if t.get("age_group") == age))
                for age in ages},
        host_teams=_host_teams(problem, ages, hosts),
    )


def _site(problem, teams, age_group, host, day, half, ice, free, start_step) -> list[Site]:
    """The site when it has ice, a host team and enough teams for a full tournament."""
    minutes = int((problem.get("ice_time_minutes") or {}).get(age_group) or 0)
    starts = _starts(ice.windows, minutes, start_step)
    withdrawn = withdrawn_team_identities_for_tournament(problem, "", age_group, day.isoformat())
    free = [team for team in free if team not in withdrawn]
    pool = sum(1 for team in teams if team[2] == age_group and team not in withdrawn)
    size = compute_effective_tournament_shape(
        age_group, pool,
        configured_rounds=(problem.get("rounds_per_tournament") or {}).get(age_group),
        parallel_game_capacity=(problem.get("parallel_games") or {}).get(age_group),
    ).effective_team_count
    has_host = any(clubs_represent_same_club(team[0], host) for team in free)
    if not (minutes and starts and size and has_host and len(free) >= size):
        return []
    return [Site(age_group, host, ice.arena, day, half, minutes, starts, size, tuple(free), ice.confirmed)]


def _starts(windows: Iterable[tuple[int, int]], minutes: int, step: int) -> tuple[int, ...]:
    """Each round start time in a window, and the start of the window itself."""
    found = set()
    for left, right in windows:
        found |= {left} | set(range(-(-left // step) * step, right - minutes + 1, step))
        if left + minutes > right:
            found.discard(left)
    return tuple(sorted(found))


def _days_played(active: Iterable[Mapping[str, Any]]) -> dict[TeamIdentity, list[date]]:
    played: dict[TeamIdentity, list[date]] = {}
    for tournament in active:
        for team in tournament.get("teams") or []:
            if not team.get("guest"):
                identity = team_identity(team, str(tournament.get("age_group") or ""))
                played.setdefault(identity, []).append(date.fromisoformat(str(tournament["date"])))
    return played


def _requests(constraints, teams, gap_days):
    """Days a team is away, the days between its tournaments, and teams that must not meet."""
    away: set[tuple[TeamIdentity, date]] = set()
    gaps: dict[TeamIdentity, int] = {team: gap_days for team in teams}
    apart = []
    for constraint in constraints:
        named = [team_identity(team) for team in constraint.get("teams") or []]
        kind = constraint.get("type")
        if kind == MINIMUM_GAP and named[0] in gaps:
            gaps[named[0]] = max(gaps[named[0]], int(constraint.get("min_days") or 0))
        if kind not in (TEAM_UNAVAILABLE, OPPONENT_AVOIDANCE):
            continue
        first = date.fromisoformat(str(constraint["date_from"]))
        last = date.fromisoformat(str(constraint.get("date_to") or constraint["date_from"]))
        if kind == OPPONENT_AVOIDANCE:
            apart.append((named[0], named[1], first, last))
        else:
            away |= {(named[0], date.fromordinal(day)) for day in range(first.toordinal(), last.toordinal() + 1)}
    return away, gaps, tuple(apart)


def _room(problem, teams, played, split) -> dict[tuple[TeamIdentity, str], int]:
    room = {}
    for team, record in teams.items():
        counts = Counter(str(tournament_half(day, split)) for day in played.get(team, ()))
        for half in HALVES:
            target = resolve_half_target(team, problem, half, team=record) or 0
            room[team, half] = max(0, target - counts[half])
    return room


def _host_teams(problem, ages, hosts) -> dict[str, dict[str, int]]:
    owners = [team_identity(team) for team in eligible_hosting_teams(problem)]
    return {
        age: {host: sum(1 for team in owners if team[2] == age and clubs_represent_same_club(team[0], host))
              for host in hosts}
        for age in ages
    }


__all__ = ["ExtraTournamentProblem", "FreeIce", "HostDay", "ShortageKey", "Site", "build_extra_tournament_problem"]
