"""Find a host and start time for one tournament from its own participants.

The search is bounded and ordered: the responsible host on the planned date,
then the same host on another date, then rosters built around clubs that still
owe hosting. Nothing is committed here; the caller records the result once the
roster is final.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, List, Optional, Set, Tuple

from tournament_scheduler.hosting.assignment import slot_search_host_order
from tournament_scheduler.hosting.representation import constituent_clubs
from tournament_scheduler.models import Game, Team
from tournament_scheduler.planning.planner_counters import release_month
from tournament_scheduler.planning.planning_run import PlanningRun
from tournament_scheduler.repair.responsibility_preserving import find_same_host_date_placement
from tournament_scheduler.shape.occupancy import occupancy_components, round_count_for_games

Slot = Tuple[str, str, str]


@dataclass
class RosterAttempt:
    """One possible roster with what follows from it."""

    participants: List[Team]
    games: List[Game]
    duration_evidence: Dict[str, Any]
    # Derived only from the participants' own physical clubs, never from an
    # unrelated club that would later have to be forced into the roster.
    candidate_hosts: List[str]


@dataclass
class TournamentPlacement:
    """The search for one tournament, and the evidence it leaves behind."""

    run: PlanningRun
    age_group: str
    tournament_date: date
    period: Optional[str]
    original_host: str
    planned_roster_size: Optional[int]
    already_used_today: Optional[Set[str]]
    # Filled when the chosen slot is a movable interval the host controls
    # rather than free ice. Shared by every attempt, so whichever one succeeds
    # records its evidence.
    slot_evidence: Dict[str, Any] = field(default_factory=dict)
    # Hosts actually searched, in order. Kept apart from the candidate hosts
    # so the evidence never claims an untried host was searched.
    hosts_tried: List[str] = field(default_factory=list)
    same_host_dates_checked: List[str] = field(default_factory=list)
    same_host_date_repair_applied: bool = False
    alternate_rosters_tried: int = 0

    def __post_init__(self) -> None:
        planner = self.run.planner
        self._host_constituents = set(constituent_clubs(self.original_host))
        # Without calendar or reservation data, or an ice time for the age
        # group, the slot search returns at once without trying any host. Its
        # ``None`` then means "nothing to search", not "no free slot".
        self.search_active = bool(
            (planner.events_by_club or self.run.reserved_events_by_club)
            and planner.ice_time_for_age_group.get(self.age_group)
        )

    def attempt(self, participants: List[Team]) -> RosterAttempt:
        planner = self.run.planner
        games = planner._generate_tournament_games(
            self.age_group, participants, planner._parallel_games_for(self.age_group)
        )
        return RosterAttempt(
            participants=participants,
            games=games,
            duration_evidence=occupancy_components(
                self.age_group, planner.ice_time_for_age_group, round_count_for_games(games)
            ).as_dict(),
            candidate_hosts=planner._participant_derived_host_candidates(
                participants=participants,
                age_group=self.age_group,
                original_host=self.original_host,
                tournament_date=self.tournament_date,
                host_targets_by_age=self.run.host_targets_by_age,
                host_counts_by_age=self.run.host_counts_by_age,
            ),
        )

    def search_host(self, attempt: RosterAttempt) -> str:
        """The host to search first.

        A joint host assignment (such as "Jutul/Jar") keeps its own search
        order when at least one of its clubs is among the participants;
        otherwise the search starts from the best participant-derived host.
        """
        represented = self._host_constituents & set(attempt.candidate_hosts)
        return self.original_host if represented else attempt.candidate_hosts[0]

    def find(self, first: RosterAttempt) -> Tuple[RosterAttempt, Optional[Slot]]:
        """Return the roster to use and its slot, or *first* and ``None``."""
        represented = self._host_constituents & set(first.candidate_hosts)
        # Calendar convenience may decide whether the intended host can be
        # placed automatically, but it must not hand the tournament to another
        # club while the intended host is represented and still owes hosting.
        self._host_is_responsible = bool(represented) and any(
            self.run.hosting_shortfall(self.age_group, club) > 0 for club in self._host_constituents
        )
        slot = self._search_planned_date(first)
        if slot is None:
            slot = self._search_same_host_on_other_date(first)
        if slot is None and self.search_active:
            return self._search_alternate_rosters(first, represented)
        return first, slot

    def _search_planned_date(self, attempt: RosterAttempt) -> Optional[Slot]:
        host = self.search_host(attempt)
        fallback_hosts = None if self._host_is_responsible else attempt.candidate_hosts
        self._record_hosts_tried(host, fallback_hosts)
        return self._find_slot(self.tournament_date, host, attempt.games, fallback_hosts)

    def _find_slot(
        self, when: date, host: str, games: List[Game], fallback_hosts: Optional[List[str]]
    ) -> Optional[Slot]:
        return self.run.planner._find_slot_for_tournament(
            when,
            host,
            self.age_group,
            games,
            candidate_hosts=fallback_hosts,
            reserved_events_by_club=self.run.reserved_events_by_club,
            placement_evidence=self.slot_evidence,
        )

    def _record_hosts_tried(self, host: str, fallback_hosts: Optional[List[str]]) -> None:
        for searched in slot_search_host_order(self.run.planner, host, self.age_group, fallback_hosts):
            if searched not in self.hosts_tried:
                self.hosts_tried.append(searched)

    def _search_same_host_on_other_date(self, attempt: RosterAttempt) -> Optional[Slot]:
        """Move the tournament to another free date for the responsible host only."""
        if not (self.search_active and self._host_is_responsible):
            return None
        run, planner = self.run, self.run.planner
        participant_keys = {planner._team_key(team) for team in attempt.participants}
        # Do not take a date already given to this age group; later
        # tournaments may need their teams.
        occupied_dates = {when for when, age_group in run.scheduled if age_group == self.age_group}

        def is_acceptable(candidate: date) -> bool:
            if candidate in occupied_dates:
                return False
            if run.period_for_date(candidate) != run.period_for_date(self.tournament_date):
                return False
            if participant_keys & run.teams_used_by_date.get((candidate, self.age_group), set()):
                return False
            # The date schedule already avoided age groups that share players
            # on one date; do not reintroduce such a clash here.
            return (
                planner._check_overlap_collision(candidate, self.age_group, run.scheduled_age_groups_by_date) is None
            )

        def search(candidate: date) -> Optional[Slot]:
            self._record_hosts_tried(self.original_host, None)
            return self._find_slot(candidate, self.original_host, attempt.games, None)

        found = find_same_host_date_placement(
            current_date=self.tournament_date,
            candidate_dates=sorted(run.free_dates, key=lambda d: (abs((d - self.tournament_date).days), d)),
            slot_search=search,
            is_acceptable_date=is_acceptable,
        )
        for checked in found.dates_checked:
            if checked.isoformat() not in self.same_host_dates_checked:
                self.same_host_dates_checked.append(checked.isoformat())
        if not found.repaired:
            return None
        assert found.chosen_date is not None and found.chosen_slot is not None
        self._move_to(found.chosen_date)
        return found.chosen_slot

    def _move_to(self, new_date: date) -> None:
        planner, by_date = self.run.planner, self.run.scheduled_age_groups_by_date
        release_month(planner, self.tournament_date)
        ages_on_old_date = by_date.get(self.tournament_date)
        if ages_on_old_date and self.age_group in ages_on_old_date:
            ages_on_old_date.remove(self.age_group)
        self.tournament_date = new_date
        planner._record_month(new_date)
        by_date.setdefault(new_date, []).append(self.age_group)
        self.same_host_date_repair_applied = True

    def _search_alternate_rosters(
        self, first: RosterAttempt, represented: Set[str]
    ) -> Tuple[RosterAttempt, Optional[Slot]]:
        """Retry with rosters that favour a club which still owes hosting.

        Such a club can have a registered, eligible team that the default
        fairness scoring never picks, which would starve its hosting even
        though a legal roster exists. Clubs are tried one at a time, largest
        shortfall first: a roster built around all of them could fail where a
        roster built around one succeeds. The retry stays local to this
        tournament and never touches the date schedule or other placements.
        """
        if self._host_is_responsible:
            # The intended host still owns this obligation, so an alternate
            # roster must keep that same host represented.
            clubs = sorted(represented)
        else:
            clubs = sorted(
                (
                    club
                    for club in self.run.host_targets_by_age.get(self.age_group, {})
                    if self.run.hosting_shortfall(self.age_group, club) > 0 and club not in first.candidate_hosts
                ),
                key=lambda club: (-self.run.hosting_shortfall(self.age_group, club), club),
            )
        for club in clubs:
            self.alternate_rosters_tried += 1
            participants = self.run.planner._select_participants(
                self.age_group,
                self.period,
                exclude_team_keys=self.already_used_today,
                planned_roster_size=self.planned_roster_size,
                hosting_priority_clubs={self.original_host, club},
            )
            if not participants or {t.club for t in participants} == {t.club for t in first.participants}:
                continue
            attempt = self.attempt(participants)
            if not attempt.candidate_hosts:
                continue
            if self._host_is_responsible and not self._host_constituents & set(attempt.candidate_hosts):
                continue
            slot = self._search_planned_date(attempt)
            if slot is None:
                slot = self._search_same_host_on_other_date(attempt)
            if slot is not None:
                return attempt, slot
        return first, None
