"""Roster changes that would give a club with too few tournaments one more place.

Works on who plays where, and on nothing else: it lists the changes that lower a shortage without
raising another one, best first. Whether a change is allowed is not decided here. The canonical
batch dry-run judges every change that :mod:`.shortage_search` proposes.

A change is one direct step: the team takes an open place, or the place of a team that can spare
one. A rotation through several teams is a combinatorial search and belongs on the CP-SAT
maintenance path (ADR 0008), not here.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any

from tournament_scheduler.participation.shortages import club_shortages
from tournament_scheduler.participation.targets import (
    LATE_ENTRY_KEY,
    SEASON_SCOPE,
    TeamIdentity,
    split_date_for,
)
from tournament_scheduler.participation.withdrawals import withdrawn_team_identities_for_tournament
from tournament_scheduler.planning.candidate_identity import _parse_date
from tournament_scheduler.planning.candidate_participation_checks import (
    evaluate_candidate_participation,
    manual_participation_placements,
)
from tournament_scheduler.planning.half import tournament_half
from tournament_scheduler.season.request_constraints import team_identity
from tournament_scheduler.shape.guest_slots import capacity_places

ShortageKey = tuple[str, str, str]
Ledger = dict[ShortageKey, dict[str, Any]]
#: One team joins (+1) or leaves (-1) a tournament in one half of the season.
Step = tuple[TeamIdentity, str, int]


@dataclass(frozen=True)
class RosterChange:
    """One batch operation, and the memberships it changes."""

    operation: dict[str, str]
    #: Every (tournament, team) whose membership the operation changes.
    touched: frozenset[tuple[str, TeamIdentity]]
    order: tuple[Any, ...]


class AgeGroupRosters:
    """Who plays in each tournament of one age group, while changes are tried on it."""

    def __init__(self, plan: Mapping[str, Any], problem: Mapping[str, Any], age_group: str,
                 changeable: frozenset[str]) -> None:
        tournaments = [t for t in plan.get("tournaments") or [] if not t.get("cancelled")]
        split = split_date_for(problem, tournaments)
        self.age_group = age_group
        self._problem = {**problem, "teams": [t for t in problem.get("teams") or [] if t.get("age_group") == age_group]}
        if split is not None:
            self._problem["christmas_split_date"] = split.isoformat()
        self._capacity = int((problem.get("parallel_games") or {}).get(age_group) or 0) * 2
        self._entry = {team_identity(t, age_group): str(t.get(LATE_ENTRY_KEY) or "") for t in self._problem["teams"]}
        self._registered = sorted(self._entry)
        self._teams: dict[str, set[TeamIdentity]] = {}
        self._reserved: dict[str, int] = {}
        self._date: dict[str, str] = {}
        self._half: dict[str, str] = {}
        self._withdrawn: dict[str, set[TeamIdentity]] = {}
        for t in tournaments:
            day = _parse_date(t.get("date"))
            if str(t.get("age_group") or "") != age_group or day is None:
                continue
            tid = str(t["id"])
            self._teams[tid] = {team_identity(x, age_group) for x in t.get("teams") or [] if not x.get("guest")}
            self._reserved[tid] = capacity_places(t) - len(self._teams[tid])
            self._date[tid], self._half[tid] = day.isoformat(), str(tournament_half(day, split))
            self._withdrawn[tid] = withdrawn_team_identities_for_tournament(problem, tid, age_group, self._date[tid])
        self._changeable = sorted((tid for tid in self._teams if tid in changeable), key=lambda x: (self._date[x], x))
        self._effects: dict[frozenset[Step], int] = {}

    def shortages(self, moved: frozenset[Step] = frozenset()) -> Ledger:
        """The shortages now, or as they would be after the given steps."""
        rows = manual_participation_placements(self._evaluate(moved), self._problem, set())
        return {(row["club"], row["age_group"], row["scope"]): row for row in club_shortages(rows)}

    def missing_places(self, scope: str) -> int:
        """Places that the targets ask for beyond what all tournaments in the period can hold."""
        name = "season_target" if scope == SEASON_SCOPE else f"{scope}_target"
        wanted = sum(int(row.get(name) or 0) for row in self._evaluate().teams
                     if not self._left((row["club"], row["label"], row["age_group"]), scope))
        room = sum(self._capacity - self._reserved[tid] for tid in self._teams if self._in_scope(tid, scope))
        return max(0, wanted - room)

    @property
    def capacity(self) -> int:
        return self._capacity

    def has_changeable(self, scope: str) -> bool:
        return any(self._in_scope(tid, scope) for tid in self._changeable)

    def withdrawn(self, shortage: ShortageKey) -> bool:
        """Whether every team behind the shortage has withdrawn from the rest of the period."""
        teams = [team for team in self._registered if team[0] == shortage[0]]
        return bool(teams) and all(self._left(team, shortage[2]) for team in teams)

    def _left(self, team: TeamIdentity, scope: str) -> bool:
        remaining = [tid for tid in self._changeable if self._in_scope(tid, scope)]
        return bool(remaining) and all(team in self._withdrawn[tid] for tid in remaining)

    def apply(self, change: RosterChange) -> None:
        for tid, team in change.touched:
            self._teams[tid] ^= {team}
        self._effects.clear()

    def changes_for(self, shortage: ShortageKey) -> list[RosterChange]:
        """Every change that lowers this shortage and raises none, best first."""
        found = []
        for team, tid in self._openings(shortage):
            for spared in self._places_in(tid):
                gain = self._gain(team, tid, spared)
                if gain:
                    found.append(self._change(gain, team, tid, spared))
        return sorted(found, key=lambda change: change.order)

    def _openings(self, shortage: ShortageKey) -> Iterator[tuple[TeamIdentity, str]]:
        club, _, scope = shortage
        for team in self._registered:
            for tid in self._changeable:
                if team[0] == club and self._in_scope(tid, scope) and self._can_join(team, tid):
                    yield team, tid

    def _places_in(self, tid: str) -> list[TeamIdentity | None]:
        """The places a team could take: an open one (``None``) or that of each team there."""
        has_room = len(self._teams[tid]) + self._reserved[tid] < self._capacity
        return [*([None] if has_room else []), *sorted(self._teams[tid])]

    def _can_join(self, team: TeamIdentity, tid: str) -> bool:
        return (self._date[tid] not in self._dates_of(team) and team not in self._withdrawn[tid]
                and self._entry.get(team, "") <= self._date[tid])

    def _dates_of(self, team: TeamIdentity) -> set[str]:
        return {self._date[tid] for tid, teams in self._teams.items() if team in teams}

    def _gain(self, team: TeamIdentity, tid: str, spared: TeamIdentity | None) -> int:
        """Missing places removed in total; 0 if any shortage grows."""
        half = self._half[tid]
        moved = frozenset({(team, half, 1)} | ({(spared, half, -1)} if spared is not None else set()))
        if moved not in self._effects:
            self._effects[moved] = self._effect(moved)
        return self._effects[moved]

    def _effect(self, moved: frozenset[Step]) -> int:
        before = {key: row["missing"] for key, row in self.shortages().items()}
        after = {key: row["missing"] for key, row in self.shortages(moved).items()}
        grows = any(missing > before.get(key, 0) for key, missing in after.items())
        return 0 if grows else sum(before.values()) - sum(after.values())

    def _evaluate(self, moved: frozenset[Step] = frozenset()) -> Any:
        rosters = {tid: set(teams) for tid, teams in self._teams.items()}
        for team, half, count in moved:
            # Only the number of tournaments per half matters, so any fitting tournament will do.
            tid = next(t for t in sorted(rosters) if self._half[t] == half and (team in rosters[t]) == (count < 0))
            rosters[tid] ^= {team}
        tournaments = [
            {"id": tid, "date": self._date[tid], "age_group": self.age_group,
             "teams": [dict(zip(("club", "label", "age_group"), team, strict=True)) for team in sorted(teams)]}
            for tid, teams in sorted(rosters.items())
        ]
        return evaluate_candidate_participation({"tournaments": tournaments}, self._problem)

    def _in_scope(self, tid: str, scope: str) -> bool:
        return scope in (SEASON_SCOPE, self._half[tid])

    def _change(self, gain: int, team: TeamIdentity, tid: str, spared: TeamIdentity | None) -> RosterChange:
        operation = {"op": "add_participant", "tournament_id": tid, "add_team": team[1]}
        if spared is not None:
            operation = {"op": "replace_participant", "tournament_id": tid, "remove_team": spared[1],
                         "add_team": team[1]}
        day = date.fromisoformat(self._date[tid])
        rest = min((abs((day - date.fromisoformat(other)).days) for other in self._dates_of(team)), default=99)
        # Most help first, then an open place before a displaced team. The spacing class only makes a good
        # candidate come early; the rules on spacing are in the dry-run.
        order = (-gain, spared is not None, 0 if rest >= 14 else 1 if rest >= 7 else 2, self._date[tid], tid,
                 spared or ("", "", ""), team)
        touched = {(tid, team)} | ({(tid, spared)} if spared is not None else set())
        return RosterChange(operation, frozenset(touched), order)


__all__ = ["AgeGroupRosters", "Ledger", "RosterChange", "ShortageKey"]
