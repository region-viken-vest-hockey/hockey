"""Season planning engine: builds the first schedule for a season.

`SeasonPlanner` holds the configuration and the running counters. Each step of
``build_plan`` lives in one focused module and is bound here as a method, so a
step always reaches the others through the planner:

``season_build``
    the order of the steps in ``build_plan``
``season_targets``
    how many tournaments each team should play
``date_schedule_builders``, ``date_schedule_search``, ``date_schedule_scoring``
    which dates each age group plays on
``planning_run``, ``tournament_building``, ``tournament_placement``
    roster, host, start time and games for each date
``planner_counters``, ``unplaced_obligations``, ``arena_day_sequence``
    bookkeeping, tournaments that could not be placed and shared arena days
``plan_metrics``, ``plan_findings``, ``participation_shortfalls``
    scores and the work the finished plan leaves for people
``planner_results``
    the read-only view of all of it
"""

from __future__ import annotations

import random
from collections import Counter
from datetime import date
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from tournament_scheduler.hosting import assignment
from tournament_scheduler.hosting.candidate_selection import participant_derived_host_candidates
from tournament_scheduler.models import CalendarEvent, DatePreference, Game, Roster, Team, team_key
from tournament_scheduler.participation.fairness_model import SeasonFairnessModel
from tournament_scheduler.participation.fairness_scoring import DEFAULT_FAIRNESS_THRESHOLDS, build_fairness_gate
from tournament_scheduler.planning import (
    arena_day_sequence,
    date_schedule_builders,
    date_schedule_scoring,
    date_schedule_search,
    participant_selection,
    participation_shortfalls,
    planner_counters,
    planner_warnings,
    season_build,
    season_targets,
    unplaced_obligations,
)
from tournament_scheduler.planning.config_contract import DEFAULT_MAX_HOSTING_DEVIATION
from tournament_scheduler.planning.penalty_hints import normalize_penalty_hints, relax_thresholds
from tournament_scheduler.planning.planner_results import PlannerResults
from tournament_scheduler.rules.report import rules_report as _rules_report
from tournament_scheduler.scheduler import TournamentScheduler
from tournament_scheduler.shape import game_generation
from tournament_scheduler.shape.identity import allocate_tournament_id


class SeasonPlanner(PlannerResults):
    """Greedy season-plan builder on top of `TournamentScheduler`."""

    def __init__(
        self,
        scheduler: TournamentScheduler,
        roster: Roster,
        club_arenas: Dict[str, str],
        parallel_games_for_age_group: Optional[Dict[str, int]] = None,
        round_length_for_age_group: Optional[Dict[str, int]] = None,
        ice_time_for_age_group: Optional[Dict[str, int]] = None,
        rounds_per_tournament_for_age_group: Optional[Dict[str, int]] = None,
        target_tournament_count: Optional[int] = None,
        participation_targets_by_age_group: Optional[Dict[str, Dict[str, int]]] = None,
        max_club_teams_per_tournament: int = 1,
        max_game_count_spread: int = 2,
        max_early_finish_gap_days: int = 60,
        max_hosting_deviation: int = DEFAULT_MAX_HOSTING_DEVIATION,
        max_hosting_days_per_month: int | None = None,
        max_month_deviation_ratio: float = 0.5,
        events_by_club: Optional[Dict[str, List[CalendarEvent]]] = None,
        club_calendar_status: Optional[Dict[str, str]] = None,
        shared_host_decisions: Optional[Dict[Tuple[str, str], str]] = None,
        club_busy_intervals: Optional[Mapping[str, List[Dict[str, str]]]] = None,
        fairness_thresholds: Optional[Dict[str, float]] = None,
        fairness_model: Optional[SeasonFairnessModel] = None,
        date_preferences: Optional[List[DatePreference]] = None,
        preferanse_vekt_by_age_group: Optional[Dict[str, float]] = None,
        seed: Optional[int] = None,
        penalty_hints: Optional[Dict[str, float]] = None,
        allow_penalty_hint_relaxation: bool = True,
        cheap_baseline: bool = False,
    ):
        self.scheduler = scheduler
        self.roster = roster
        self.club_arenas = club_arenas
        self.parallel_games_for_age_group = parallel_games_for_age_group or {}
        self.round_length_for_age_group = round_length_for_age_group or {}
        self.ice_time_for_age_group = ice_time_for_age_group or dict(self.round_length_for_age_group)
        self.rounds_per_tournament_for_age_group = rounds_per_tournament_for_age_group or {}
        self.target_tournament_count = target_tournament_count
        self.participation_targets_by_age_group = {
            age_group: dict(targets)
            for age_group, targets in (participation_targets_by_age_group or {}).items()
        }
        self.max_club_teams_per_tournament = max_club_teams_per_tournament
        self.max_game_count_spread = max_game_count_spread
        self.max_early_finish_gap_days = max_early_finish_gap_days
        self.max_hosting_deviation = max_hosting_deviation
        self.max_hosting_days_per_month = max_hosting_days_per_month

        self._duplicate_team_labels = {
            label for label, count in Counter(team.label for team in roster.teams).items() if count > 1
        }
        self._hosting_pool_keys: Optional[Set[Tuple[str, str, str]]] = None
        self._club_load_warnings = []
        self._hosting_warnings = []
        self._unresolved_hosting_obligations = []
        self._unresolved_external_conflicts = []
        self._unresolved_participation_shortfalls = []
        self._unresolved_tournament_placements = []
        self._game_count_warnings = []
        self._month_load_warnings = []
        self._per_team_share_warnings = []
        self._feasibility_warnings = []
        self._fallback_host_substitutions = []
        self._baseline_timings = {}
        self._temporal_coverage: List = []
        self._team_dates: Dict[str, Set[date]] = {}
        self._allocated_tournament_ids: set[str] = set()
        teams_per_club_and_age = Counter((team.club, team.age_group) for team in roster.teams)
        self._club_age_group_team_counts: Dict[str, int] = {
            self._team_key(team): teams_per_club_and_age[(team.club, team.age_group)] for team in roster.teams
        }

        self._month_counts: Dict[Tuple[int, int], int] = {}
        # Distinct hosting dates per (club, (year, month)), so date scoring can
        # avoid months where the predicted host is already at its limit.
        self._hosting_days_by_club_month: Dict[Tuple[str, Tuple[int, int]], Set[date]] = {}
        self._grouped_with: Dict[str, Set[str]] = {}
        self._team_game_counts: Dict[str, int] = {}
        self._running_game_counts: Dict[str, int] = {}
        self._team_last_date: Dict[str, date] = {}
        self._opponent_history: Dict[frozenset, int] = {}
        self._invite_counts: Dict[str, int] = {}
        self._tournament_participations: Dict[str, int] = {}
        self._reset_counters()

        self.max_month_deviation_ratio = max_month_deviation_ratio
        self.events_by_club = events_by_club or {}
        self.available_calendar_clubs = set(self.events_by_club.keys())
        # Per-club calendar evidence ("known"/"unknown"), so a missing or
        # blocked calendar is never treated as "entire window free".
        self.club_calendar_status: Dict[str, str] = dict(club_calendar_status or {})
        # Explicit decisions on which club of a joint registration (such as
        # "Kongsberg/Tønsberg") hosts, keyed by (registration, age_group), so
        # calendar convenience never picks the winner once one was made.
        self.shared_host_decisions: Dict[Tuple[str, str], str] = dict(shared_host_decisions or {})
        self.club_busy_intervals: Dict[str, List[Dict[str, str]]] = dict(club_busy_intervals or {})
        self.fairness_thresholds = {**DEFAULT_FAIRNESS_THRESHOLDS, **(fairness_thresholds or {})}
        # The canonical decision-driven path sees the scores and chooses its
        # own next step, so it records the hints without relaxing anything.
        self.penalty_hints: Dict[str, float] = normalize_penalty_hints(penalty_hints)
        self.allow_penalty_hint_relaxation = allow_penalty_hint_relaxation
        if self.penalty_hints and allow_penalty_hint_relaxation:
            relax_thresholds(self)
        self.fairness_model = fairness_model or SeasonFairnessModel()
        self.date_preferences: List[DatePreference] = date_preferences or []
        self.preferanse_vekt_by_age_group: Dict[str, float] = preferanse_vekt_by_age_group or {}
        self._rng: random.Random = random.Random(seed)
        # Build only a cheap, feasible date schedule: enough to seed the
        # Stage 3 optimizer, which searches the result anyway.
        self.cheap_baseline = cheap_baseline

    def _reset_counters(self) -> None:
        planner_counters.reset_search_counters(self)
        planner_counters.reset_half_participations(self)
        # Before/after split of an explicit season-wide target, per team.
        self._team_half_target_cache: Dict[str, Dict[str, int]] = {}

    def _team_key(self, team: Team) -> str:
        return team_key(team, self._duplicate_team_labels)

    def restrict_hosting_pool(self, eligible_teams: Optional[Sequence[Dict[str, Any]]]) -> None:
        """Limit hosting coverage to a canonical eligible pool (``eligible_hosting_teams``); ``None`` restores the roster."""
        self._hosting_pool_keys = (
            None
            if eligible_teams is None
            else {(str(t.get("club")), str(t.get("label")), str(t.get("age_group"))) for t in eligible_teams}
        )

    def hosting_pool_teams(self) -> List[Team]:
        keys = self._hosting_pool_keys
        return [t for t in self.roster.teams if keys is None or (t.club, t.label, t.age_group) in keys]

    def allocate_tournament_id(self) -> str:
        """Allocate a durable ID for a newly-created logical tournament."""
        tournament_id = allocate_tournament_id(self._allocated_tournament_ids)
        self._allocated_tournament_ids.add(tournament_id)
        return tournament_id

    def _parallel_games_for(self, age_group: str) -> int:
        return max(1, self.parallel_games_for_age_group.get(age_group, 1))

    def _generate_tournament_games(
        self, age_group: str, participants: Sequence[Team], parallel_games: int
    ) -> List[Game]:
        configured = self.rounds_per_tournament_for_age_group.get(age_group)
        rounds = max(1, configured) if isinstance(configured, int) else None
        return game_generation.generate_tournament_games(participants, parallel_games, rounds)

    # Bound steps, so callers and the modules above share one entry per step.
    build_plan = season_build.build_plan
    _team_target_tournament_count = season_targets.team_target_tournament_count
    _team_at_target = season_targets.team_at_target
    _team_half_target_tournament_count = season_targets.team_half_target_tournament_count
    _has_split_tournament_targets = season_targets.has_split_tournament_targets
    _split_tournament_counts_for_age_groups = season_targets.split_tournament_counts_for_age_groups
    _christmas_split_date = staticmethod(season_targets.christmas_split_date)
    _build_greedy_date_schedule = date_schedule_builders.build_greedy_date_schedule
    _build_split_date_schedule = date_schedule_builders.build_split_date_schedule
    _build_split_greedy_date_schedule = date_schedule_builders.build_split_greedy_date_schedule
    _build_global_date_schedule = date_schedule_search.build_global_date_schedule
    _repair_date_schedule = date_schedule_search.repair_date_schedule
    _score_date_schedule = date_schedule_scoring.score_date_schedule
    _position_penalty_lower_bound = date_schedule_scoring.position_penalty_lower_bound
    _score_candidate_date = date_schedule_scoring.score_candidate_date
    _expected_monthly_load = staticmethod(date_schedule_scoring.expected_monthly_load)
    month_load_ratio = date_schedule_scoring.month_load_ratio
    _record_month = planner_counters.record_month
    _record_grouping = planner_counters.record_grouping
    _record_opponent_history = planner_counters.record_opponent_history
    _check_overlap_collision = planner_counters.check_overlap_collision
    recompute_tournament_participations = planner_counters.recompute_tournament_participations
    _record_unresolved_placement = unplaced_obligations.record_unresolved_placement
    _sequence_same_arena_day_start_times = arena_day_sequence.sequence_same_arena_day_start_times
    _reservation_event_for_tournament = arena_day_sequence.reservation_event_for_tournament
    DEFAULT_TOURNAMENT_START_TIME = arena_day_sequence.DEFAULT_TOURNAMENT_START_TIME
    ARENA_DAY_SEQUENCE_BUFFER_MINUTES = arena_day_sequence.ARENA_DAY_SEQUENCE_BUFFER_MINUTES
    _compute_club_participation_fairness = participation_shortfalls.compute_club_participation_fairness
    _compute_participation_shortfalls_and_fairness = participation_shortfalls.compute_participation_shortfalls_and_fairness
    _pick_spread_dates = participant_selection.pick_spread_dates
    _target_tournaments_for_age_group = participant_selection.target_tournaments_for_age_group
    _next_age_group = participant_selection.next_age_group
    _select_participants = participant_selection.select_participants
    _max_teams_for = participant_selection.max_teams_for
    _max_club_teams_for = participant_selection.max_club_teams_for
    _deficit_score = participant_selection.deficit_score
    _pick_least_recently_grouped = participant_selection.pick_least_recently_grouped
    _assign_hosts = assignment.assign_hosts
    _find_slot_for_tournament = assignment.find_slot_for_tournament
    _hosting_targets_for_age_group = assignment.hosting_targets_for_age_group
    _default_target_count = staticmethod(assignment.default_target_count)
    _participant_derived_host_candidates = participant_derived_host_candidates
    _build_fairness_gate = build_fairness_gate
    _compute_game_counts = planner_warnings.compute_game_counts
    _scan_game_count_warnings = planner_warnings.scan_game_count_warnings
    _scan_per_team_share_warnings = planner_warnings.scan_per_team_share_warnings
    _scan_feasibility_warnings = planner_warnings.scan_feasibility_warnings
    _scan_month_load_warnings = planner_warnings.scan_month_load_warnings
    _scan_club_load_warnings = planner_warnings.scan_club_load_warnings
    _hosting_fairness_breakdown = planner_warnings.hosting_fairness_breakdown
    _scan_hosting_warnings = planner_warnings.scan_hosting_warnings
    generate_round_robin_games = staticmethod(game_generation.generate_round_robin_games)
    _arena_counts = staticmethod(game_generation.arena_counts)
    _diversity_score = game_generation.diversity_score
    _pairwise_matchup_score = game_generation.pairwise_matchup_score
    _month_balance_score = game_generation.month_balance_score
    rules_report = _rules_report
