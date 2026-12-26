"""Bookkeeping shared by every tournament built in one ``build_plan`` call."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Sequence, Set, Tuple

from tournament_scheduler.hosting.assignment import hosting_targets_for_age_group
from tournament_scheduler.models import CalendarEvent, SeasonPlan
from tournament_scheduler.planning import half as planning_half

if TYPE_CHECKING:
    from tournament_scheduler.planning.season_planner import SeasonPlanner


@dataclass
class PlanningRun:
    planner: SeasonPlanner
    plan: SeasonPlan
    scheduled: List[Tuple[date, str]]
    free_dates: Sequence[date]
    split_date: Optional[date]
    has_split_targets: bool
    host_targets_by_age: Dict[str, Dict[str, int]] = field(default_factory=dict)
    host_counts_by_age: Dict[str, Dict[str, int]] = field(default_factory=dict)
    reserved_events_by_club: Dict[str, List[CalendarEvent]] = field(default_factory=dict)
    scheduled_age_groups_by_date: Dict[date, List[str]] = field(default_factory=dict)
    # Two tournaments for one age group can land on the same date (parallel
    # pools or venues). Eligibility is otherwise governed only by season and
    # half targets, so without this a team below its target could be picked
    # for both, which the verifier rejects as playing twice on one date.
    teams_used_by_date: Dict[Tuple[date, str], Set[str]] = field(default_factory=dict)
    collisions: List[Tuple[date, str, str]] = field(default_factory=list)

    def prepare_hosting(self) -> None:
        for age_group, count in Counter(age_group for _, age_group in self.scheduled).items():
            self.host_targets_by_age[age_group] = hosting_targets_for_age_group(self.planner, age_group, count)
            self.host_counts_by_age[age_group] = {}

    def period_for_date(self, tournament_date: date) -> Optional[str]:
        """The half a date belongs to, or ``None`` without split targets.

        Without configured before/after targets both halves would fall back to
        the same season-wide number, which would let a team reach that target
        once in *each* half.
        """
        half = planning_half.tournament_half(tournament_date, self.split_date)
        return half if self.has_split_targets and half in ("before_christmas", "after_christmas") else None

    def hosting_shortfall(self, age_group: str, club: str) -> int:
        """How many more tournaments *club* should host in *age_group*."""
        target = self.host_targets_by_age.get(age_group, {}).get(club, 0)
        return target - self.host_counts_by_age.get(age_group, {}).get(club, 0)

    def record_unplaced(self, entry: Dict[str, Any], *, tournament_date: date, age_group: str) -> None:
        self.planner._record_unresolved_placement(
            entry,
            tournament_date=tournament_date,
            age_group=age_group,
            scheduled_age_groups_by_date=self.scheduled_age_groups_by_date,
            collisions=self.collisions,
        )
