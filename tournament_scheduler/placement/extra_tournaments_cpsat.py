"""CP-SAT model that places extra tournaments: host, day, start time and teams together.

Separate from the Stage 3 participant model, where every tournament already has its place
(ADR 0008). The goals are solved in order, and a later one never costs an earlier one:

1. as few missing places as possible;
2. as few teams as possible over their target;
3. hosting shared by the number of teams each club has;
4. as little driving as possible.

One worker, a fixed seed and a work budget give the same answer on every machine.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from tournament_scheduler.clubs.distances import distance
from tournament_scheduler.hosting.representation import clubs_represent_same_club
from tournament_scheduler.participation.targets import SEASON_SCOPE, TeamIdentity
from tournament_scheduler.placement.extra_tournaments import ExtraTournamentProblem, Site
from tournament_scheduler.planning.contract import HARD_MAX_CLUB_TEAMS_PER_TOURNAMENT
from tournament_scheduler.stage3.cpsat_budget import SolveBudget
from tournament_scheduler.stage3.cpsat_lexicographic import solve_lexicographic

MISSING, OVER, HOSTING, DRIVING = "missing_places", "places_over_target", "hosting_balance", "driving_km"


@dataclass(frozen=True)
class ExtraTournament:
    site: Site
    start: int
    #: The host's own teams first.
    teams: tuple[TeamIdentity, ...]


@dataclass(frozen=True)
class ExtraTournamentSolution:
    #: ``optimal``, ``feasible`` (the work ran out before the proof) or ``unknown`` (no answer).
    status: str
    tournaments: tuple[ExtraTournament, ...] = ()
    missing_places: int | None = None
    #: No choice within the same limits can leave fewer missing places than this.
    proven_least_missing: int | None = None
    goals: tuple[dict[str, Any], ...] = field(default=())


def solve_extra_tournaments(
    problem: ExtraTournamentProblem, *, max_new: int, max_per_host: int, work: float
) -> ExtraTournamentSolution:
    """Choose at most *max_new* extra tournaments, and at most *max_per_host* at each host."""
    total = sum(problem.shortages.values())
    if not problem.sites or not total:
        return ExtraTournamentSolution("optimal", (), total, total)
    from ortools.sat.python import cp_model

    model = cp_model.CpModel()
    chosen = _Model(model, problem)
    chosen.limit(max_new, max_per_host)
    solver = cp_model.CpSolver()
    solver.parameters.num_search_workers = 1
    solver.parameters.random_seed = 0
    diagnostics: list[dict[str, Any]] = []
    status = solve_lexicographic(
        model, solver, chosen.choices(), chosen.goals(), {}, diagnostics, SolveBudget.of(0, work))
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return ExtraTournamentSolution("unknown", goals=tuple(diagnostics))
    first = diagnostics[0]
    return ExtraTournamentSolution(
        "optimal" if status == cp_model.OPTIMAL else "feasible",
        _earliest_starts(chosen.read(solver)),
        int(first["objective_value"]),
        int(first["proven_bound"]),
        tuple(diagnostics),
    )


class _Model:
    def __init__(self, model: Any, problem: ExtraTournamentProblem) -> None:
        self._model, self._problem = model, problem
        self._start = {(i, start): model.NewBoolVar(f"start_{i}_{start}")
                       for i, site in enumerate(problem.sites) for start in site.starts}
        self._plays = {(i, team): model.NewBoolVar(f"plays_{i}_{n}")
                       for i, site in enumerate(problem.sites) for n, team in enumerate(site.teams)}
        self._open = [model.NewBoolVar(f"open_{i}") for i in range(len(problem.sites))]
        for i, site in enumerate(problem.sites):
            self._roster(i, site)
        self._one_at_a_time()
        self._rest()

    def choices(self) -> dict[Any, Any]:
        return {**self._start, **self._plays}

    def limit(self, max_new: int, max_per_host: int) -> None:
        self._model.Add(sum(self._open) <= max_new)
        for opened in self._by_host(lambda site: site.host_club).values():
            self._model.Add(sum(opened) <= max_per_host)

    def _by_host(self, key: Any) -> dict[Any, list[Any]]:
        groups: dict[Any, list[Any]] = defaultdict(list)
        for site, opened in zip(self._problem.sites, self._open, strict=True):
            groups[key(site)].append(opened)
        return dict(sorted(groups.items()))

    def _roster(self, i: int, site: Site) -> None:
        """A full roster with the host in it, and the club limit; or no tournament and no teams."""
        model, opened = self._model, self._open[i]
        model.Add(sum(self._start[i, start] for start in site.starts) == opened)
        plays = {team: self._plays[i, team] for team in site.teams}
        model.Add(sum(plays.values()) == site.size * opened)
        for variable in plays.values():
            model.AddImplication(variable, opened)
        model.Add(sum(v for team, v in plays.items() if clubs_represent_same_club(team[0], site.host_club)) >= opened)
        for club in sorted({team[0] for team in plays}):
            same = [v for team, v in plays.items() if team[0] == club]
            if len(same) > HARD_MAX_CLUB_TEAMS_PER_TOURNAMENT:
                model.Add(sum(same) <= HARD_MAX_CLUB_TEAMS_PER_TOURNAMENT * opened)
        for one, other, first, last in self._problem.apart:
            if first <= site.day <= last and one in plays and other in plays:
                model.Add(plays[one] + plays[other] <= 1)

    def _one_at_a_time(self) -> None:
        """Two extra tournaments never share the ice."""
        ice: dict[tuple[str, date], list[Any]] = defaultdict(list)
        for (i, start), variable in self._start.items():
            site = self._problem.sites[i]
            ice[site.arena, site.day].append(
                self._model.NewOptionalFixedSizeIntervalVar(start, site.minutes, variable, f"ice_{i}_{start}"))
        for intervals in ice.values():
            self._model.AddNoOverlap(intervals)

    def _rest(self) -> None:
        """At most one extra tournament for a team in each run of days as long as its rest."""
        by_team: dict[TeamIdentity, list[tuple[date, Any]]] = defaultdict(list)
        for (i, team), variable in self._plays.items():
            by_team[team].append((self._problem.sites[i].day, variable))
        for team, days in sorted(by_team.items()):
            length = max(1, self._problem.gap_days[team])
            for first in sorted({day for day, _ in days}):
                together = [v for day, v in days if 0 <= (day - first).days < length]
                if len(together) > 1:
                    self._model.Add(sum(together) <= 1)
            if team in self._problem.hard_room:
                self._model.Add(sum(v for _, v in days) <= self._problem.hard_room[team])

    def goals(self) -> list[tuple[str, list[Any]]]:
        return [(MISSING, self._missing()), (OVER, self._over()), (HOSTING, self._hosting()),
                (DRIVING, self._driving())]

    def _missing(self) -> list[Any]:
        terms = []
        for n, (key, places) in enumerate(sorted(self._problem.shortages.items())):
            club, age_group, scope = key
            added = [v for (i, team), v in self._plays.items() if (team[0], team[2]) == (club, age_group)
                     and scope in (SEASON_SCOPE, self._problem.sites[i].half)]
            terms.append(self._at_least(f"missing_{n}", places, places - sum(added)))
        return terms

    def _over(self) -> list[Any]:
        added: dict[tuple[TeamIdentity, str], list[Any]] = defaultdict(list)
        for (i, team), variable in self._plays.items():
            added[team, self._problem.sites[i].half].append(variable)
        return [self._at_least(f"over_{n}", len(terms), sum(terms) - self._problem.room.get(key, 0))
                for n, (key, terms) in enumerate(sorted(added.items(), key=lambda item: item[0]))]

    def _hosting(self) -> list[Any]:
        """How far each host is above its share, counted in tournaments times teams."""
        terms = []
        by_age = self._by_host(lambda site: (site.age_group, site.host_club))
        for n, ((age_group, host), opened) in enumerate(by_age.items()):
            weights, hosted = self._problem.host_teams[age_group], self._problem.hosted[age_group]
            every = [v for (age, _), group in by_age.items() if age == age_group for v in group]
            teams, share = sum(weights.values()), weights[host]
            most = (hosted.get(host, 0) + len(opened)) * teams
            above = (hosted.get(host, 0) + sum(opened)) * teams - share * (sum(hosted.values()) + sum(every))
            terms.append(self._at_least(f"hosting_{n}", most, above))
        return terms

    def _driving(self) -> list[Any]:
        return [km * variable for (i, team), variable in self._plays.items()
                if (km := distance(team[0], self._problem.sites[i].host_club))]

    def _at_least(self, name: str, most: int, value: Any) -> Any:
        variable = self._model.NewIntVar(0, most, name)
        self._model.Add(variable >= value)
        return variable

    def read(self, solver: Any) -> list[ExtraTournament]:
        found = []
        for i, site in enumerate(self._problem.sites):
            if not solver.Value(self._open[i]):
                continue
            teams = [team for team in site.teams if solver.Value(self._plays[i, team])]
            teams.sort(key=lambda team: (not clubs_represent_same_club(team[0], site.host_club), team))
            start = next(start for start in site.starts if solver.Value(self._start[i, start]))
            found.append(ExtraTournament(site, start, tuple(teams)))
        return found


def _earliest_starts(tournaments: Iterable[ExtraTournament]) -> tuple[ExtraTournament, ...]:
    """Keep the order at each arena, and start each tournament as early as the ice allows."""
    moved, busy_until = [], defaultdict(int)
    for item in sorted(tournaments, key=lambda t: (t.site.day, t.site.arena, t.start)):
        ice = (item.site.arena, item.site.day)
        start = next(start for start in item.site.starts if start >= busy_until[ice])
        busy_until[ice] = start + item.site.minutes
        moved.append(ExtraTournament(item.site, start, item.teams))
    return tuple(moved)


__all__ = ["ExtraTournament", "ExtraTournamentSolution", "solve_extra_tournaments"]
