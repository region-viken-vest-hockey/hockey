"""Canonical scheduling rule/objective/obligation catalog.

This module is deliberately *metadata only*. It is the one searchable place
that answers, for every recurring scheduling semantic:

    What is this rule called?
    What kind of semantic is it?
    What does it mean?
    Where does its authoritative truth/verification live?
    Which configuration/fact feeds it?
    Which action/search paths must preserve it?
    Which tests prove it?
    How is it exposed in operator evidence/reporting?
    Which other semantics must take precedence over it?

The deterministic implementations named by each entry remain the executable
truth. The catalog never verifies a candidate, never scores a plan and never
generates rule code; it is navigation/identity metadata so an agent (or a
report) can locate the owning facade and tests before editing behavior.

Design constraints (from the issue):

* exactly one primary ``classification`` per entry;
* no generic rules DSL and no rule engine;
* no planner/verifier imports -- entries reference modules by dotted string,
  so this module stays a leaf dependency that any layer may import;
* stable IDs contain no club/age-group/date/season names;
* ``precedes``/``depends_on`` express the small amount of precedence that
  actually matters (for hosting: coverage before proportional balance) without
  becoming a rule engine.

``validate_catalog`` is consumed by the conformance guards in
``tests/test_rule_catalog.py``. The generated agent-facing ownership table in
``docs/architecture/rule-catalog.md`` is rendered by
``tournament_scheduler.rules.catalog_doc``.
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tournament_scheduler.rules.evidence_categories import EVIDENCE_CATEGORIES

# --- classification vocabulary ------------------------------------------------

HARD_CONSTRAINT = "hard_constraint"
OPERATIONAL_OBLIGATION = "operational_obligation"
SOFT_OBJECTIVE = "soft_objective"
OPERATOR_DECISION = "operator_decision"
FACT_EVIDENCE_SEMANTIC = "fact_evidence_semantic"

CLASSIFICATIONS: tuple[str, ...] = (
    HARD_CONSTRAINT,
    OPERATIONAL_OBLIGATION,
    SOFT_OBJECTIVE,
    OPERATOR_DECISION,
    FACT_EVIDENCE_SEMANTIC,
)

CLASSIFICATION_LABELS: dict[str, str] = {
    HARD_CONSTRAINT: "Hard constraint",
    OPERATIONAL_OBLIGATION: "Operational obligation",
    SOFT_OBJECTIVE: "Soft objective",
    OPERATOR_DECISION: "Operator decision",
    FACT_EVIDENCE_SEMANTIC: "Fact / evidence semantic",
}

STATUS_ACTIVE = "active"
STATUS_LEGACY = "legacy"
STATUS_COMPATIBILITY_ONLY = "compatibility-only"

STATUSES: tuple[str, ...] = (STATUS_ACTIVE, STATUS_LEGACY, STATUS_COMPATIBILITY_ONLY)

# --- priority tiers -----------------------------------------------------------
# Lower number = higher priority. The canonical precedence owner: adoption/repair
# comparison derives which regression may be auto-waived from these tiers rather
# than restating them. ``STRONG_GOAL`` is a soft objective that the operator is
# expected to actively defend (participation targets, hosting balance, home
# representation) but that is still not a legality rule.

TIER_HARD = 0
TIER_OPERATIONAL_OBLIGATION = 1
TIER_STRONG_GOAL = 2
TIER_SOFT = 3

TIER_LABELS: dict[int, str] = {
    TIER_HARD: "hard (0)",
    TIER_OPERATIONAL_OBLIGATION: "operational obligation (1)",
    TIER_STRONG_GOAL: "strong goal (2)",
    TIER_SOFT: "soft (3)",
}

_DEFAULT_TIER_BY_CLASSIFICATION: dict[str, int] = {
    HARD_CONSTRAINT: TIER_HARD,
    OPERATIONAL_OBLIGATION: TIER_OPERATIONAL_OBLIGATION,
    SOFT_OBJECTIVE: TIER_SOFT,
}

# Tiers an explicit ``priority_tier`` may declare, and the classification each
# requires. ``strong_goal`` refines a soft objective; it never changes legality.
_TIER_CLASSIFICATION_REQUIREMENT: dict[int, str] = {
    TIER_HARD: HARD_CONSTRAINT,
    TIER_OPERATIONAL_OBLIGATION: OPERATIONAL_OBLIGATION,
    TIER_STRONG_GOAL: SOFT_OBJECTIVE,
}

# Generated agent-facing ownership table. Keep in one place so the renderer and
# the conformance guard agree.
CATALOG_DOC_PATH = Path("docs/architecture/rule-catalog.md")


@dataclass(frozen=True)
class RuleEntry:
    """One catalogued scheduling semantic.

    ``precedes`` lists lower-priority rule IDs this semantic must be satisfied
    before. ``depends_on`` lists rule IDs whose own satisfaction this semantic
    is contingent on. Both reference other catalog IDs and are validated.
    """

    id: str
    classification: str
    meaning: str
    canonical_owner: str
    input_source: str
    verifier_owner: str = ""
    mutation_providers: tuple[str, ...] = ()
    search_providers: tuple[str, ...] = ()
    evidence_projection: tuple[str, ...] = ()
    tests: tuple[str, ...] = ()
    status: str = STATUS_ACTIVE
    verifier_codes: tuple[str, ...] = ()
    finding_codes: tuple[str, ...] = ()
    score_paths: tuple[str, ...] = ()
    precedes: tuple[str, ...] = ()
    depends_on: tuple[str, ...] = ()
    waivable: bool = True
    # Material adoption-regression codes (``repair.adoption_guard``) this rule
    # owns. A regression code resolves to exactly one rule, whose tier governs it.
    # Diagnostic-only codes are deliberately not registered: they are never
    # material and keep the default soft tier.
    regression_codes: tuple[str, ...] = ()
    # Codes that only describe a before/after schedule difference. They resolve to a
    # rule for identity and never affect an adoption tier or a finding.
    comparison_codes: tuple[str, ...] = ()
    # Explicit tier; ``None`` derives it from the classification.
    priority_tier: int | None = None
    # Convergence-direction grouping for finding codes this rule owns, as
    # ``(finding_code, direction)`` pairs. A code without a pair keeps the
    # category-derived direction. Each pair's code must be in ``finding_codes``.
    convergence_directions: tuple[tuple[str, str], ...] = ()


# ---------------------------------------------------------------------------
# Hard constraints
# ---------------------------------------------------------------------------

_HARD: tuple[RuleEntry, ...] = (
    RuleEntry(
        id="team_age_group_exact",
        classification=HARD_CONSTRAINT,
        meaning="Every team participating in a tournament belongs to that tournament's age group.",
        canonical_owner="tournament_scheduler.planning.contract",
        input_source="planning_problem.teams[].age_group + candidate tournament age_group",
        verifier_owner="tournament_scheduler.planning.contract.verify_candidate",
        mutation_providers=("tournament_scheduler.planning.participant_selection",),
        search_providers=("tournament_scheduler.repair.search_neighborhood",),
        evidence_projection=("verify_candidate.violations", "rules_model age_group_exact_match"),
        tests=("tests/test_planning_contract.py",),
        verifier_codes=("age_group_mismatch",),
    ),
    RuleEntry(
        id="team_unique_in_tournament",
        classification=HARD_CONSTRAINT,
        meaning="A team may appear at most once in a single tournament.",
        canonical_owner="tournament_scheduler.planning.contract",
        input_source="candidate tournament roster",
        verifier_owner="tournament_scheduler.planning.contract.verify_candidate",
        mutation_providers=("tournament_scheduler.planning.participant_selection",),
        search_providers=("tournament_scheduler.repair.search_neighborhood",),
        evidence_projection=("verify_candidate.violations",),
        tests=("tests/test_planning_contract.py",),
        verifier_codes=("duplicate_team_in_tournament",),
    ),
    RuleEntry(
        id="team_unique_per_date",
        classification=HARD_CONSTRAINT,
        meaning="A team may not be scheduled in two different tournaments on the same date.",
        canonical_owner="tournament_scheduler.planning.contract",
        input_source="candidate tournament dates + roster",
        verifier_owner="tournament_scheduler.planning.contract.verify_candidate",
        mutation_providers=("tournament_scheduler.planning.participant_selection",),
        search_providers=("tournament_scheduler.repair.search_neighborhood",),
        evidence_projection=("verify_candidate.violations", "rules_model no_same_date_double_participation"),
        tests=("tests/test_planning_contract.py",),
        verifier_codes=("duplicate_participation_same_date",),
    ),
    RuleEntry(
        id="tournament_roster_shape",
        classification=HARD_CONSTRAINT,
        meaning=(
            "A tournament has an admissible, avoidable-by-free participant shape: even teams and "
            "no pause/bye rounds (or the exact age-group team count where configured). An "
            "input-constrained scarce shape is surfaced separately, never as a soft preference. "
            "An active season/age-group participation withdrawal also makes the team ineligible "
            "for the whole age group until it is explicitly released."
        ),
        canonical_owner="tournament_scheduler.shape.effective_shape",
        input_source=(
            "planning_problem registered pool + rounds_per_tournament, reduced for the age group "
            "by durable, revision-bound participation_withdrawals records "
            "(tournament_scheduler.participation.withdrawals) until an explicit verified release; "
            "the registered roster is never rewritten"
        ),
        verifier_owner="tournament_scheduler.planning.contract.verify_candidate",
        mutation_providers=(
            "tournament_scheduler.planning.participant_roster_sizing",
            "tournament_scheduler.application.canonical_season.withdrawal",
        ),
        search_providers=("tournament_scheduler.repair.participant_roster",),
        evidence_projection=("verify_candidate.violations", "verify_candidate.input_constrained_shapes"),
        tests=(
            "tests/test_effective_tournament_shape.py",
            "tests/test_planning_contract.py",
            "tests/test_participant_removal.py",
        ),
        verifier_codes=("bye_team_not_allowed", "withdrawn_team_participating"),
        finding_codes=("input_constrained_shape",),
    ),
    RuleEntry(
        id="tournament_durable_identity",
        classification=HARD_CONSTRAINT,
        meaning=(
            "Every active tournament carries exactly one non-empty durable id, active ids are "
            "unique, and every lineage, manual pin or operator-waiver reference names a known "
            "tournament id. Ids are opaque lifecycle identifiers and are never derived from "
            "mutable placement fields. Structural: never operator-waivable."
        ),
        canonical_owner="tournament_scheduler.shape.identity",
        input_source="candidate tournaments[].id/derived_from, identity_registry, manual_adjustments, operator_waivers scope",
        verifier_owner="tournament_scheduler.planning.contract.verify_candidate",
        mutation_providers=("tournament_scheduler.pipeline.tournament_updater", "tournament_scheduler.planning.season_planner"),
        evidence_projection=("verify_candidate.violations",),
        tests=("tests/test_tournament_identity.py", "tests/test_rule_catalog.py"),
        verifier_codes=(
            "missing_tournament_id",
            "duplicate_tournament_id",
            "unknown_lineage_tournament_id",
            "unknown_pinned_tournament_id",
            "unknown_waiver_tournament_id",
        ),
        waivable=False,
    ),
    RuleEntry(
        id="club_hard_max",
        classification=HARD_CONSTRAINT,
        meaning="At most three teams from one club may participate in one tournament.",
        canonical_owner="tournament_scheduler.planning.contract",
        input_source="candidate tournament roster club labels",
        verifier_owner="tournament_scheduler.planning.contract.verify_candidate",
        mutation_providers=("tournament_scheduler.planning.participant_selection",),
        search_providers=("tournament_scheduler.repair.search_neighborhood", "tournament_scheduler.stage3.cpsat_club_cap"),
        evidence_projection=("verify_candidate.violations",),
        tests=("tests/test_planning_contract.py",),
        verifier_codes=("club_hard_max_exceeded",),
    ),
    RuleEntry(
        id="tournament_ice_booking_duration",
        classification=HARD_CONSTRAINT,
        meaning=(
            "A tournament's configured ice_time_minutes is the complete hall occupancy window. "
            "It must be at least the actual rounds times round length plus the per-round "
            "changeover buffer. A proposed placement must also meet any governing "
            "per-series-round booking floor. A source-confirmed accepted booking interval "
            "below the planned round structure is recorded exactly at the reconciliation "
            "boundary and surfaced as a durable `ice_time_playing_minimum` feasibility finding "
            "(the plan must adapt, not the recorded booking), not a new-placement violation; "
            "it stays factual even when its format is operationally unusable. "
            "The governing floor (`ice_time_governing_minimum`) is a slot-search rule only: it "
            "applies when looking for an empty slot and is never a violation, finding, warning "
            "or follow-up when reconciling planned tournaments against booked ice or calendar "
            "evidence (booking status, calendar refresh, findings, audit, export, seal; ADR 0005 rule 4)."
        ),
        canonical_owner="tournament_scheduler.shape.occupancy",
        input_source="planning_problem ice_time_minutes + round_length_minutes + generated round count",
        verifier_owner="tournament_scheduler.planning.contract.verify_candidate",
        evidence_projection=("verify_candidate.violations", "verify_final_candidate.booking_feasibility_warnings"),
        tests=("tests/test_occupancy.py", "tests/test_planning_contract.py", "tests/test_stage1_config.py"),
        verifier_codes=("ice_time_playing_minimum", "ice_time_governing_minimum"),
        finding_codes=("booking_feasibility_warnings",),
        waivable=False,
    ),
    RuleEntry(
        id="arena_interval_non_overlap",
        classification=HARD_CONSTRAINT,
        meaning=(
            "Two tournaments must never require the same arena in overlapping datetime "
            "intervals. A failure to evaluate the interval data is itself a blocking "
            "verification result, not a silent pass."
        ),
        canonical_owner="tournament_scheduler.booking.arena_conflicts",
        input_source="candidate start_time/duration + arena identity",
        verifier_owner="tournament_scheduler.planning.contract.verify_candidate",
        mutation_providers=("tournament_scheduler.booking.arena_conflict_decision", "tournament_scheduler.repair.date_policy_relocation"),
        search_providers=("tournament_scheduler.repair.search_neighborhood",),
        evidence_projection=("verify_candidate.violations", "plan.arena_day_collisions", "rules_model arena_day_collisions"),
        tests=("tests/test_arena_conflicts.py", "tests/test_planning_contract.py"),
        verifier_codes=("arena_interval_conflict", "arena_interval_check_failed"),
    ),
    RuleEntry(
        id="tournament_capacity",
        classification=HARD_CONSTRAINT,
        meaning="A tournament must not exceed its configured participant capacity.",
        canonical_owner="tournament_scheduler.planning.contract",
        input_source="planning_problem tournament sizing config",
        verifier_owner="tournament_scheduler.planning.contract.verify_candidate",
        mutation_providers=("tournament_scheduler.planning.participant_roster_sizing",),
        evidence_projection=("verify_candidate.violations", "rules_model tournament_capacity"),
        tests=("tests/test_planning_contract.py",),
        verifier_codes=("tournament_over_capacity",),
    ),
    RuleEntry(
        id="tournament_min_size",
        classification=HARD_CONSTRAINT,
        meaning="A tournament with enough registered teams in its age group must have at least three participants.",
        canonical_owner="tournament_scheduler.planning.verification",
        input_source="planning_problem registered pool + candidate capacity",
        verifier_owner="tournament_scheduler.planning.verification.verify_final_candidate",
        mutation_providers=("tournament_scheduler.repair.underfilled_roster",),
        evidence_projection=("verify_final_candidate.violations",),
        tests=("tests/test_final_verification.py",),
        verifier_codes=("tournament_under_minimum",),
    ),
    RuleEntry(
        id="parallel_capacity",
        classification=HARD_CONSTRAINT,
        meaning="A tournament must not schedule more concurrent games than the configured parallel capacity.",
        canonical_owner="tournament_scheduler.planning.verification",
        input_source="planning_problem parallel_games + generated games",
        verifier_owner="tournament_scheduler.planning.verification.verify_final_candidate",
        mutation_providers=("tournament_scheduler.shape.game_generation",),
        evidence_projection=("verify_final_candidate.violations",),
        tests=("tests/test_final_verification.py",),
        verifier_codes=("parallel_capacity_exceeded",),
    ),
    RuleEntry(
        id="registered_teams_only",
        classification=HARD_CONSTRAINT,
        meaning="Every RVV participant of a tournament must exist in the registered roster (guests are explicit, separate places).",
        canonical_owner="tournament_scheduler.planning.contract",
        input_source="planning_problem.teams",
        verifier_owner="tournament_scheduler.planning.contract.verify_candidate",
        mutation_providers=("tournament_scheduler.planning.participant_selection",),
        evidence_projection=("verify_candidate.violations", "rules_model registered_teams_only"),
        tests=("tests/test_planning_contract.py",),
        verifier_codes=("unregistered_team",),
    ),
    RuleEntry(
        id="valid_tournament_date",
        classification=HARD_CONSTRAINT,
        meaning="A tournament must carry a parseable date; a missing/invalid date is structural corruption.",
        canonical_owner="tournament_scheduler.planning.contract",
        input_source="candidate tournament date",
        verifier_owner="tournament_scheduler.planning.contract.verify_candidate",
        evidence_projection=("verify_candidate.violations",),
        tests=("tests/test_planning_contract.py",),
        verifier_codes=("invalid_date",),
        waivable=False,
    ),
    RuleEntry(
        id="date_within_window",
        classification=HARD_CONSTRAINT,
        meaning="Every tournament date lies inside the configured planning/season window.",
        canonical_owner="tournament_scheduler.planning.contract",
        input_source="planning_problem start/end date",
        verifier_owner="tournament_scheduler.planning.contract.verify_candidate",
        mutation_providers=("tournament_scheduler.repair.date_policy_relocation",),
        evidence_projection=("verify_candidate.violations", "rules_model date_within_planning_window"),
        tests=("tests/test_planning_contract.py",),
        verifier_codes=("date_outside_window",),
    ),
    RuleEntry(
        id="holiday_date_admissible",
        classification=HARD_CONSTRAINT,
        meaning="Tournaments must not be scheduled on canonically excluded holiday dates for the planning window.",
        canonical_owner="tournament_scheduler.planning.date_policy",
        input_source="planning_problem window -> derived date exclusions",
        verifier_owner="tournament_scheduler.planning.contract.verify_candidate",
        mutation_providers=("tournament_scheduler.repair.date_policy_relocation",),
        evidence_projection=("verify_candidate.violations", "rules_model holiday_dates_not_used"),
        tests=("tests/test_holiday_date_policy.py",),
        verifier_codes=("holiday_date_used",),
    ),
    RuleEntry(
        id="banned_dates_not_used",
        classification=HARD_CONSTRAINT,
        meaning="Tournaments must not be scheduled on an operator-banned global date.",
        canonical_owner="tournament_scheduler.season.banned_dates",
        input_source="decisions.json banned dates projected into the planning problem",
        verifier_owner="tournament_scheduler.planning.contract.verify_candidate",
        mutation_providers=("canonical season batch", "tournament_scheduler.repair.date_policy_relocation"),
        evidence_projection=("verify_candidate.violations", "season banned-dates --json"),
        tests=("tests/test_canonical_banned_dates.py",),
        verifier_codes=("banned_date_used",),
    ),
    RuleEntry(
        id="excluded_host_club_not_used",
        classification=HARD_CONSTRAINT,
        meaning="A club explicitly excluded as host for a scope must not host there.",
        canonical_owner="tournament_scheduler.planning.contract",
        input_source="planning_problem manual_adjustments excluded_host_clubs",
        verifier_owner="tournament_scheduler.planning.contract.verify_candidate",
        mutation_providers=("tournament_scheduler.repair.host_placement",),
        search_providers=("tournament_scheduler.repair.search_neighborhood",),
        evidence_projection=("verify_candidate.violations", "rules_model excluded_host_clubs_not_used"),
        tests=("tests/test_planning_contract.py",),
        verifier_codes=("excluded_host_club_used",),
    ),
    RuleEntry(
        id="host_representation",
        classification=HARD_CONSTRAINT,
        meaning=(
            "A tournament's host club must be represented by its own participating team "
            "(shared/joint registrations count for either constituent). This is the hard "
            "representation invariant; proportional hosting balance is a separate soft objective."
        ),
        canonical_owner="tournament_scheduler.hosting.representation",
        input_source="candidate host_club + tournament roster",
        verifier_owner="tournament_scheduler.planning.contract.verify_candidate",
        mutation_providers=("tournament_scheduler.repair.host_team_missing", "tournament_scheduler.repair.placement_preserving_roster"),
        search_providers=("tournament_scheduler.repair.search_neighborhood",),
        evidence_projection=("verify_candidate.violations",),
        tests=("tests/test_stage3_optimizer_host_representation.py", "tests/test_host_team_missing_repair.py"),
        verifier_codes=("host_team_missing",),
        precedes=("hosting_age_group_coverage", "hosting_proportional_balance"),
    ),
    RuleEntry(
        id="locked_date_preserved",
        classification=HARD_CONSTRAINT,
        meaning="A canonical locked date must still have a scheduled tournament.",
        canonical_owner="tournament_scheduler.season.baseline_overlay",
        input_source="canonical decisions.json locked dates",
        verifier_owner="tournament_scheduler.planning.contract.verify_candidate",
        evidence_projection=("verify_candidate.violations", "rules_model locked_dates_preserved"),
        tests=("tests/test_canonical_baseline.py",),
        verifier_codes=("locked_date_missing",),
    ),
    RuleEntry(
        id="pinned_tournament_preserved",
        classification=HARD_CONSTRAINT,
        meaning="A pinned tournament id must remain present in the candidate.",
        canonical_owner="tournament_scheduler.season.baseline_overlay",
        input_source="canonical decisions.json pinned tournament ids",
        verifier_owner="tournament_scheduler.planning.contract.verify_candidate",
        evidence_projection=("verify_candidate.violations", "rules_model pinned_tournaments_preserved"),
        tests=("tests/test_canonical_baseline.py",),
        verifier_codes=("pinned_tournament_missing",),
    ),
    RuleEntry(
        id="canonical_locked_tournament_preserved",
        classification=HARD_CONSTRAINT,
        meaning="An approved/placement-locked canonical tournament must not be dropped by replanning.",
        canonical_owner="tournament_scheduler.season.baseline_overlay",
        input_source="canonical decisions.json locks",
        verifier_owner="tournament_scheduler.season.baseline_overlay.verify_canonical_locks",
        evidence_projection=("verify_candidate.violations",),
        tests=("tests/test_canonical_baseline.py",),
        verifier_codes=("canonical_locked_tournament_missing",),
        waivable=False,
    ),
    RuleEntry(
        id="canonical_placement_preserved",
        classification=HARD_CONSTRAINT,
        meaning="A placement-locked canonical tournament keeps its protected placement fields.",
        canonical_owner="tournament_scheduler.season.baseline_overlay",
        input_source="canonical decisions.json locks",
        verifier_owner="tournament_scheduler.season.baseline_overlay.verify_canonical_locks",
        evidence_projection=("verify_candidate.violations", "season protections"),
        tests=("tests/test_canonical_baseline.py", "tests/test_approval_lifecycle.py"),
        verifier_codes=("canonical_placement_locked",),
        waivable=False,
    ),
    RuleEntry(
        id="canonical_participants_preserved",
        classification=HARD_CONSTRAINT,
        meaning="A participant-locked canonical tournament keeps its protected participant list.",
        canonical_owner="tournament_scheduler.season.baseline_overlay",
        input_source="canonical decisions.json locks",
        verifier_owner="tournament_scheduler.season.baseline_overlay.verify_canonical_locks",
        evidence_projection=("verify_candidate.violations", "season protections"),
        tests=("tests/test_canonical_baseline.py", "tests/test_approval_lifecycle.py"),
        verifier_codes=("canonical_participants_locked",),
        waivable=False,
    ),
    RuleEntry(
        id="completed_dates_closed_to_repair",
        classification=HARD_CONSTRAINT,
        meaning="A repair must not add or move a tournament to a day before its explicit reference day.",
        canonical_owner="tournament_scheduler.season.completed_tournaments",
        input_source="explicit as-of reference day of the repair command",
        verifier_owner="tournament_scheduler.planning.contract.verify_candidate",
        evidence_projection=("verify_candidate.violations",),
        tests=("tests/test_completed_tournament_protection.py",),
        verifier_codes=("completed_date_used",),
        waivable=False,
    ),
    RuleEntry(
        id="played_tournament_preserved",
        classification=HARD_CONSTRAINT,
        meaning=(
            "A tournament dated before today keeps its placement, length, roster, guest places and "
            "cancellation, and no tournament is added or moved to a day already past, unless an "
            "operator records a correction with a reason."
        ),
        canonical_owner="tournament_scheduler.season.completed_tournaments",
        input_source="the stored canonical plan and the day of the write",
        verifier_owner="tournament_scheduler.application.canonical_season.played_lock",
        evidence_projection=("season move --dry-run", "season batch --dry-run"),
        tests=("tests/test_played_lock.py",),
        verifier_codes=("played_tournament_changed",),
        waivable=False,
    ),
    RuleEntry(
        id="accepted_change_protection",
        classification=HARD_CONSTRAINT,
        meaning=(
            "The protected intent of an accepted maintenance change (a team's must/must-not "
            "participation, or an accepted placement field) survives later canonical mutations "
            "until an operator explicitly releases or supersedes it. A protection guards the exact "
            "result of one accepted change; it is neither the semantic request nor a baseline "
            "approval lock."
        ),
        canonical_owner="tournament_scheduler.season.change_protections",
        input_source="decisions.json change_protections (active records)",
        verifier_owner="tournament_scheduler.season.change_protections.protection_violations",
        evidence_projection=("change_protection_report", "decisions.json change_protections"),
        tests=("tests/test_season_state.py",),
        verifier_codes=("change_protection_violation",),
        waivable=False,
    ),
    RuleEntry(
        id="participation_hard_max",
        classification=HARD_CONSTRAINT,
        meaning=(
            "An explicitly configured participation hard maximum is a legality boundary and is "
            "operator-waivable. It is separate from the ordinary participation target, which is "
            "a soft objective and never a hard cap."
        ),
        canonical_owner="tournament_scheduler.participation.targets",
        input_source="planning_problem participation_hard_max / participation_hard_max_by_age_group",
        verifier_owner="tournament_scheduler.planning.contract.verify_candidate",
        mutation_providers=("tournament_scheduler.participation.deviation_repair",),
        evidence_projection=("verify_candidate.violations", "verify_candidate.waived_violations", "waiver list"),
        tests=("tests/test_participation_targets.py", "tests/test_operator_waivers.py"),
        verifier_codes=("participation_hard_max_exceeded",),
    ),
    RuleEntry(
        id="game_team_membership",
        classification=HARD_CONSTRAINT,
        meaning="Every exported game is between two declared participants of its tournament.",
        canonical_owner="tournament_scheduler.planning.verification",
        input_source="candidate tournament roster + games",
        verifier_owner="tournament_scheduler.planning.verification.verify_final_candidate",
        evidence_projection=("verify_final_candidate.violations",),
        tests=("tests/test_final_verification.py",),
        verifier_codes=("game_team_not_participant",),
    ),
    RuleEntry(
        id="valid_game_record",
        classification=HARD_CONSTRAINT,
        meaning="Every exported game record is a well-formed object with distinct participants.",
        canonical_owner="tournament_scheduler.planning.verification",
        input_source="candidate tournament games",
        verifier_owner="tournament_scheduler.planning.verification.verify_final_candidate",
        evidence_projection=("verify_final_candidate.violations",),
        tests=("tests/test_final_verification.py",),
        verifier_codes=("invalid_game_record",),
        waivable=False,
    ),
    RuleEntry(
        id="game_round_integrity",
        classification=HARD_CONSTRAINT,
        meaning="Every exported game has a valid positive round number.",
        canonical_owner="tournament_scheduler.planning.verification",
        input_source="candidate tournament games",
        verifier_owner="tournament_scheduler.planning.verification.verify_final_candidate",
        evidence_projection=("verify_final_candidate.violations",),
        tests=("tests/test_final_verification.py",),
        verifier_codes=("invalid_game_round",),
        waivable=False,
    ),
    RuleEntry(
        id="game_integrity_ambiguous_participants",
        classification=HARD_CONSTRAINT,
        meaning="A tournament's participant labels must be present and unique before game integrity can be judged.",
        canonical_owner="tournament_scheduler.planning.verification",
        input_source="candidate tournament roster labels",
        verifier_owner="tournament_scheduler.planning.verification.verify_final_candidate",
        evidence_projection=("verify_final_candidate.violations",),
        tests=("tests/test_final_verification.py",),
        verifier_codes=("game_integrity_ambiguous_participants",),
        waivable=False,
    ),
    RuleEntry(
        id="round_robin_pairing",
        classification=HARD_CONSTRAINT,
        meaning="A round-robin tournament plays every required pairing exactly once.",
        canonical_owner="tournament_scheduler.planning.verification",
        input_source="candidate tournament roster + games",
        verifier_owner="tournament_scheduler.planning.verification.verify_final_candidate",
        mutation_providers=("tournament_scheduler.shape.game_generation",),
        evidence_projection=("verify_final_candidate.violations",),
        tests=("tests/test_final_verification.py",),
        verifier_codes=("round_robin_missing_pair", "round_robin_duplicate_pair"),
    ),
    RuleEntry(
        id="team_unique_per_round",
        classification=HARD_CONSTRAINT,
        meaning="A team plays at most one game per round.",
        canonical_owner="tournament_scheduler.planning.verification",
        input_source="candidate tournament games",
        verifier_owner="tournament_scheduler.planning.verification.verify_final_candidate",
        mutation_providers=("tournament_scheduler.shape.game_generation",),
        evidence_projection=("verify_final_candidate.violations",),
        tests=("tests/test_final_verification.py",),
        verifier_codes=("team_double_booked_in_round",),
    ),
    RuleEntry(
        id="tournament_round_count",
        classification=HARD_CONSTRAINT,
        meaning="A limited-rounds tournament produces exactly the effective configured round count.",
        canonical_owner="tournament_scheduler.planning.verification",
        input_source="planning_problem rounds_per_tournament + effective shape",
        verifier_owner="tournament_scheduler.planning.verification.verify_final_candidate",
        mutation_providers=("tournament_scheduler.shape.game_generation",),
        evidence_projection=("verify_final_candidate.violations",),
        tests=("tests/test_final_verification.py",),
        verifier_codes=("configured_round_count_mismatch",),
    ),
    RuleEntry(
        id="intra_club_game_minimum",
        classification=HARD_CONSTRAINT,
        meaning="Same-club matchups are limited to the minimum required by the limited-rounds format.",
        canonical_owner="tournament_scheduler.planning.verification",
        input_source="planning_problem parallel_games + roster club labels",
        verifier_owner="tournament_scheduler.planning.verification.verify_final_candidate",
        mutation_providers=("tournament_scheduler.shape.game_generation",),
        evidence_projection=("verify_final_candidate.violations",),
        tests=("tests/test_final_verification.py",),
        verifier_codes=("avoidable_same_club_matchup",),
    ),
    RuleEntry(
        id="request_team_unavailable",
        classification=HARD_CONSTRAINT,
        meaning="A durable operator request constraint: the team must not play inside its declared unavailable date range.",
        canonical_owner="tournament_scheduler.season.request_constraints",
        input_source="canonical decisions.json request constraints",
        verifier_owner="tournament_scheduler.season.request_constraints.request_constraint_violations",
        evidence_projection=("season constraints --json", "canonical apply boundary refusals"),
        tests=("tests/test_request_constraints.py",),
        verifier_codes=("team_unavailable",),
    ),
    RuleEntry(
        id="request_minimum_gap",
        classification=HARD_CONSTRAINT,
        meaning="A durable operator request constraint: the team must keep at least the requested days between tournaments.",
        canonical_owner="tournament_scheduler.season.request_constraints",
        input_source="canonical decisions.json request constraints",
        verifier_owner="tournament_scheduler.season.request_constraints.request_constraint_violations",
        evidence_projection=("season constraints --json", "canonical apply boundary refusals"),
        tests=("tests/test_request_constraints.py",),
        verifier_codes=("minimum_gap",),
    ),
    RuleEntry(
        id="request_opponent_avoidance",
        classification=HARD_CONSTRAINT,
        meaning="A durable operator request constraint: two teams must not meet inside the declared date range.",
        canonical_owner="tournament_scheduler.season.request_constraints",
        input_source="canonical decisions.json request constraints",
        verifier_owner="tournament_scheduler.season.request_constraints.request_constraint_violations",
        evidence_projection=("season constraints --json", "canonical apply boundary refusals"),
        tests=("tests/test_request_constraints.py",),
        verifier_codes=("opponent_avoidance",),
    ),
    RuleEntry(
        id="request_rink_closed",
        classification=HARD_CONSTRAINT,
        meaning="A durable operator request constraint: no tournament is played in the rink while it is closed.",
        canonical_owner="tournament_scheduler.season.request_constraints",
        input_source="canonical decisions.json request constraints",
        verifier_owner="tournament_scheduler.season.request_constraints.request_constraint_violations",
        evidence_projection=("season constraints --json", "canonical apply boundary refusals"),
        tests=("tests/test_rink_closure.py",),
        verifier_codes=("rink_closed",),
    ),
)


# ---------------------------------------------------------------------------
# Operational obligations
# ---------------------------------------------------------------------------

_OBLIGATIONS: tuple[RuleEntry, ...] = (
    RuleEntry(
        id="hosting_age_group_coverage",
        regression_codes=("unresolved_hosting_obligation_worse",),

        classification=OPERATIONAL_OBLIGATION,
        meaning=(
            "For every (club, age_group) with at least one eligible team, the club receives "
            "at least one hosting responsibility in that age group during the season whenever "
            "the number of tournaments makes it mathematically possible. A durable, age-group "
            "withdrawal removes the retiring team from that eligible pool, so it no longer "
            "creates a hosting obligation no operation could satisfy. This is club x "
            "age-group coverage, not aggregate club hosting. A structural shortfall (fewer "
            "tournaments than clubs needing coverage) is surfaced explicitly, never hidden as "
            "a soft imbalance."
        ),
        canonical_owner="tournament_scheduler.hosting.coverage.hosting_targets_with_coverage_floor",
        input_source="planning_problem eligible teams (registered roster minus durable age-group withdrawals) + candidate tournaments (hosting_coverage_matrix)",
        verifier_owner="tournament_scheduler.hosting.coverage.hosting_coverage_matrix",
        mutation_providers=(
            "tournament_scheduler.hosting.balance_repair",
            "tournament_scheduler.repair.host_placement",
            "tournament_scheduler.repair.unplaced_placement",
            "tournament_scheduler.hosting.same_age_repair",
            "tournament_scheduler.hosting.cross_age_repair",
        ),
        search_providers=("tournament_scheduler.repair.search_neighborhood",),
        evidence_projection=(
            "plan.unresolved_hosting_obligations",
            "verify_candidate.unresolved_hosting_obligations",
            "publication_readiness unresolved_hosting",
            "rules_model hosting_obligation_coverage",
        ),
        tests=("tests/test_hosting_coverage.py", "tests/test_hosting_same_age_repair.py"),
        finding_codes=(
            "unresolved_hosting_obligations",
            "unresolved_hosting",
            "unresolved_hosting_obligation",
        ),
        score_paths=("hosting.unresolved_obligations_count",),
        precedes=("hosting_proportional_balance",),
        depends_on=("host_representation",),
    ),
    RuleEntry(
        id="hosting_responsibility",
        classification=OPERATIONAL_OBLIGATION,
        meaning=(
            "Once a hosting responsibility is assigned, calendar convenience must not silently "
            "transfer it to another club. If the responsible host has no verified automatic "
            "slot, the responsibility is preserved and the tournament becomes MANUAL PLACEMENT "
            "REQUIRED rather than moving the burden. This is a cross-path invariant over "
            "placement/repair/search."
        ),
        canonical_owner="tournament_scheduler.hosting.responsibility",
        input_source="hosting_coverage target/actual ledger + candidate physical hosting",
        verifier_owner="tournament_scheduler.hosting.responsibility.hosting_responsibility_facts",
        mutation_providers=("tournament_scheduler.repair.responsibility_preserving", "tournament_scheduler.repair.unplaced_placement"),
        evidence_projection=(
            "hosting_responsibility finding code",
            "repair/search option rejection evidence",
            "review/audit evidence",
        ),
        tests=("tests/test_hosting_responsibility.py",),
        finding_codes=("unexplained_hosting_responsibility_transfer",),
        depends_on=("hosting_age_group_coverage",),
    ),
    RuleEntry(
        id="tournament_placement_obligation",
        classification=OPERATIONAL_OBLIGATION,
        meaning=(
            "A scheduled tournament's host is chosen among its participants; when no legal and "
            "trustworthy slot exists for the responsible host, the obligation stays unresolved "
            "for manual placement instead of being given to an unrelated club."
        ),
        canonical_owner="tournament_scheduler.placement.normalization",
        input_source="candidate placements + host calendar availability",
        verifier_owner="tournament_scheduler.planning.contract.verify_candidate",
        mutation_providers=("tournament_scheduler.repair.unplaced_placement", "tournament_scheduler.repair.host_placement"),
        evidence_projection=("plan.unresolved_tournament_placements", "manual work items"),
        tests=("tests/test_placement_normalization.py", "tests/test_unplaced_placement_repair.py"),
        finding_codes=(
            "unplaced_placement",
            "unplaced_tournament_placement",
            "tournament_placement_shortfall",
            "completed_tournament_placement_shortfall",
            "planning_phase_placement_leftovers",
        ),
        convergence_directions=(("unplaced_tournament_placement", "unplaced_placement"),),
    ),
    RuleEntry(
        id="guest_reservation_integrity",
        classification=OPERATIONAL_OBLIGATION,
        meaning=(
            "A reserved guest place is a deliberate capacity reservation that counts toward "
            "capacity/ice-time shape but never toward RVV participation, hosting, fairness or "
            "travel; participant optimization/repair cannot consume it."
        ),
        canonical_owner="tournament_scheduler.shape.guest_slots",
        input_source="canonical tournament guest_slot records",
        verifier_owner="tournament_scheduler.planning.contract.verify_candidate",
        mutation_providers=("guest-fill", "guest-release"),
        evidence_projection=("season_plan.html guest places", "semantic audit guest_reservations"),
        tests=("tests/test_guest_slots.py",),
        verifier_codes=("guest_reservation_integrity",),
    ),
)


# ---------------------------------------------------------------------------
# Soft objectives
# ---------------------------------------------------------------------------

_SOFT: tuple[RuleEntry, ...] = (
    RuleEntry(
        id="hosting_proportional_balance",
        regression_codes=("hosting_balance_worse",),
        priority_tier=TIER_STRONG_GOAL,

        classification=SOFT_OBJECTIVE,
        meaning=(
            "After the age-group coverage floor is satisfied (or a structural shortfall is "
            "explicitly surfaced), remaining hosting responsibility is distributed roughly in "
            "proportion to eligible team counts. This objective is secondary to coverage: a "
            "larger club may legitimately under-host relative to its proportional target so a "
            "smaller club gets its first responsibility."
        ),
        canonical_owner="tournament_scheduler.hosting.coverage.hosting_balance_matrix",
        input_source="planning_problem eligible teams + candidate tournaments",
        verifier_owner="tournament_scheduler.hosting.coverage.material_hosting_balance_imbalances",
        mutation_providers=("tournament_scheduler.hosting.balance_repair",),
        evidence_projection=(
            "score_candidate.hosting.spread",
            "verify_candidate.hosting_balance_imbalances",
            "rules_model hosting_deviation",
        ),
        tests=("tests/test_hosting_coverage.py",),
        score_paths=("hosting.spread",),
        finding_codes=("hosting_balance_imbalances", "hosting_balance_imbalance"),
        depends_on=("hosting_age_group_coverage",),
    ),
    RuleEntry(
        id="participation_target",
        comparison_codes=("participation_count_changed", "participation_shortfall_worsened"),
        regression_codes=(
            "participation_target_deviation_worse",
            "club_pool_shortfall_worse",
            "avoidable_participation_worse",
        ),
        priority_tier=TIER_STRONG_GOAL,

        classification=SOFT_OBJECTIVE,
        meaning=(
            "The configured per-team/per-half tournament participation target is a desired "
            "optimization goal with evidenced relaxation, not an unconditional obligation or "
            "hard bound. Attainment is optimized within real season capacity; a "
            "capacity-constrained miss is not itself a planning failure."
        ),
        canonical_owner="tournament_scheduler.participation.targets",
        input_source="controlled workbook participation_targets_by_age_group / explicit team targets",
        verifier_owner="tournament_scheduler.participation.targets.evaluate_participation",
        mutation_providers=("tournament_scheduler.participation.deviation_repair",),
        search_providers=("tournament_scheduler.stage3.optimizer",),
        evidence_projection=(
            "score_candidate.participation.*",
            "verify_candidate.participation_deviations",
            "rules_model participation_target_deviation",
            "rules_model participation_shortfalls",
        ),
        tests=("tests/test_participation_targets.py",),
        finding_codes=(
            "participation_target_deviation",
            "participation_shortfalls",
            "settled_participation_shortfalls",
            "completed_participation_shortfalls",
            "participation_deviation",
        ),
        score_paths=(
            "participation.spread",
            "participation.club_pool_unresolved_avoidable_deviation_count",
            "participation.club_pool_unresolved_shortfall_count",
            "participation.club_pool_unresolved_season_total_absolute_deviation",
            "participation.club_pool_unresolved_max_team_season_deviation",
            "participation.club_pool_unresolved_half_total_absolute_deviation",
            "participation.club_pool_unresolved_max_team_half_deviation",
        ),
    ),
    RuleEntry(
        id="intra_club_participation_distribution",
        classification=SOFT_OBJECTIVE,
        meaning=(
            "Within a multi-team club and age group, participation is rotated evenly across the "
            "club's sibling team labels. An aggregate-complete but label-uneven pool is a "
            "distribution imbalance, not a missing participation opportunity."
        ),
        canonical_owner="tournament_scheduler.participation.targets",
        input_source="planning_problem club pools + candidate participations",
        verifier_owner="tournament_scheduler.participation.targets",
        mutation_providers=("tournament_scheduler.repair.intra_club_distribution",),
        evidence_projection=("verify_candidate.participation_club_pools", "rules_model club_participation_fairness"),
        tests=("tests/test_participation_targets.py", "tests/test_intra_club_distribution.py"),
        finding_codes=("intra_club_participation_distribution",),
    ),
    RuleEntry(
        id="home_representation",
        regression_codes=("home_representation_worse",),
        priority_tier=TIER_STRONG_GOAL,

        classification=SOFT_OBJECTIVE,
        meaning=(
            "When a multi-team club hosts a tournament, the club's sibling teams take turns "
            "representing it. A spread of 0-1 is balanced; hosting coverage/balance is unchanged "
            "by which sibling shows up."
        ),
        canonical_owner="tournament_scheduler.participation.home_representation",
        input_source="candidate host club + tournament roster",
        verifier_owner="tournament_scheduler.participation.home_representation",
        mutation_providers=("tournament_scheduler.repair.home_representation",),
        evidence_projection=("score_candidate.home_representation.*", "rules_model"),
        tests=("tests/test_home_representation.py",),
        finding_codes=("home_representation", "home_representation_skew"),
        score_paths=(
            "home_representation.max_material_spread",
            "home_representation.material_skew_pool_count",
        ),
    ),
    RuleEntry(
        id="opponent_repetition",
        comparison_codes=("fewer_unique_opponents", "more_repeated_opponent_excess"),
        regression_codes=("club_pair_repetition_worse",),

        classification=SOFT_OBJECTIVE,
        meaning=(
            "Teams should meet diverse opponents; repeated pairings beyond the configured "
            "expectation are minimized. The primary opponent identity is the opposing club "
            "within an age group, not the exact squad label, so a swap between sibling squads "
            "is not a new opponent. Exact squad-pair counts remain available as diagnostics."
        ),
        canonical_owner="tournament_scheduler.scoring.quality_objectives",
        input_source="candidate generated games",
        verifier_owner="tournament_scheduler.planning.contract.score_candidate",
        evidence_projection=("score_candidate.opponent_diversity.*", "rules_model pairwise_matchups"),
        tests=("tests/test_quality_objectives.py",),
        score_paths=(
            "opponent_diversity.unique_pairs",
            "opponent_diversity.pairwise_novelty",
            "opponent_diversity.max_pair_repeat",
            "opponent_diversity.pairs_meeting_3_plus",
            "opponent_diversity.max_club_pair_repeat",
            "opponent_diversity.club_pairs_meeting_3_plus",
        ),
    ),
    RuleEntry(
        id="opponent_club_diversity",
        comparison_codes=("fewer_distinct_opponent_clubs", "opponent_measure_changed"),
        regression_codes=("more_concentrated_club_exposure", "fewer_unique_opponent_clubs"),

        classification=SOFT_OBJECTIVE,
        meaning=(
            "Each individual squad should meet a variety of opposing clubs within its age "
            "group. Exposure to one club is normalized by that club's squad supply, so a "
            "large multi-squad club is not penalized merely for supplying more opponents, "
            "while genuinely concentrated exposure remains visible."
        ),
        canonical_owner="tournament_scheduler.participation.opponent_diversity",
        input_source="candidate participants and generated games",
        verifier_owner="tournament_scheduler.planning.contract.score_candidate",
        evidence_projection=("score_candidate.opponent_diversity.*",),
        tests=("tests/test_opponent_diversity.py",),
        score_paths=(
            "opponent_diversity.min_distinct_opponent_clubs",
            "opponent_diversity.max_club_exposure_index",
        ),
    ),
    RuleEntry(
        id="inter_club_diversity",
        regression_codes=("same_club_clustering_worse", "inter_club_coverage_worse"),

        classification=SOFT_OBJECTIVE,
        meaning="Tournaments should mix teams across clubs rather than concentrating same-club matchups.",
        canonical_owner="tournament_scheduler.scoring.quality_objectives",
        input_source="candidate generated games",
        verifier_owner="tournament_scheduler.planning.contract.score_candidate",
        evidence_projection=("score_candidate.opponent_diversity.inter_club_diversity",),
        tests=("tests/test_quality_objectives.py",),
        score_paths=(
            "opponent_diversity.inter_club_diversity",
            "opponent_diversity.same_club_pairing_count",
            "opponent_diversity.max_same_club_teams_per_tournament",
            "opponent_diversity.club_count_excess_over_2",
            "opponent_diversity.tournaments_with_3plus_same_club",
        ),
    ),
    RuleEntry(
        id="temporal_spacing",
        regression_codes=("more_gaps_under_7_days", "more_gaps_under_14_days"),

        classification=SOFT_OBJECTIVE,
        meaning=(
            "A fixed team's tournaments, or the distributable load of an explicitly rotatable "
            "sibling pool, should be spaced sensibly; very short turnaround gaps are minimized."
        ),
        canonical_owner="tournament_scheduler.participation.team_schedule_quality",
        input_source="candidate tournament dates plus explicit rotatable participant-pool declarations",
        verifier_owner="tournament_scheduler.planning.contract.score_candidate",
        mutation_providers=("tournament_scheduler.repair.coupled_placement",),
        evidence_projection=("score_candidate.turnaround.*", "rules_model"),
        tests=("tests/test_team_schedule_quality.py", "tests/test_fairness_temporal.py"),
        score_paths=(
            "turnaround.min_turnaround_days",
            "turnaround.gaps_under_days.7",
            "turnaround.gaps_under_days.14",
        ),
        finding_codes=("temporal_clustering",),
    ),
    RuleEntry(
        id="rotatable_participant_pool",
        regression_codes=(
            "more_unavoidable_same_day_pool_load",
            "more_unavoidable_back_to_back_days",
            "more_unavoidable_consecutive_weekends",
            "exact_label_regression_distributable_in_pool",
            "sibling_label_imbalance_worse",
            "extreme_sibling_label_imbalance",
            "severe_sibling_deprivation",
        ),
        classification=SOFT_OBJECTIVE,
        meaning=(
            "Only explicitly declared club + age-group sibling pools may distribute participant "
            "opportunities across labels; unavoidable congestion, deprivation, and extreme label "
            "imbalance remain regressions."
        ),
        canonical_owner="tournament_scheduler.participation.participant_pool_consequences",
        input_source="controlled workbook Deltakerpooler sheet and candidate tournament rosters",
        verifier_owner="tournament_scheduler.participation.team_schedule_quality",
        evidence_projection=(
            "team_consequences.*.team_level",
            "team_consequences.*.participant_pool",
            "season_findings.temporal_clustering",
        ),
        tests=("tests/test_team_schedule_quality.py", "tests/test_season_state.py"),
    ),
    RuleEntry(
        id="temporal_coverage",
        comparison_codes=("temporal_coverage_worse",),
        regression_codes=("temporal_coverage_materially_worse", "temporal_offenders_worse"),

        classification=SOFT_OBJECTIVE,
        meaning="A team's tournaments should cover the season rather than cluster in one stretch.",
        canonical_owner="tournament_scheduler.participation.temporal_coverage",
        input_source="candidate tournament dates per team",
        verifier_owner="tournament_scheduler.planning.contract.score_candidate",
        evidence_projection=("score_candidate.temporal.*",),
        tests=("tests/test_temporal_coverage.py",),
        score_paths=("temporal.max_gap_days", "temporal.offenders_count"),
    ),
    RuleEntry(
        id="travel_distance",
        comparison_codes=("travel_worse",),
        regression_codes=("travel_materially_worse",),

        classification=SOFT_OBJECTIVE,
        meaning="Estimated team travel between home and away arenas should be kept reasonable.",
        canonical_owner="tournament_scheduler.clubs.distances",
        input_source="configured club distances + candidate placements",
        verifier_owner="tournament_scheduler.planning.contract.score_candidate",
        evidence_projection=("score_candidate travel evidence", "rules_model travel detail rows"),
        tests=("tests/test_club_distances.py",),
        score_paths=("travel",),
    ),
)


# ---------------------------------------------------------------------------
# Operator decisions
# ---------------------------------------------------------------------------

_DECISIONS: tuple[RuleEntry, ...] = (
    RuleEntry(
        id="shared_host_choice",
        classification=OPERATOR_DECISION,
        meaning=(
            "A joint registration such as Kongsberg/Tønsberg can genuinely require a "
            "contextual choice of which constituent physically carries the shared hosting "
            "responsibility. This is the limited case where agent/operator judgment over "
            "deterministic registration facts is legitimate."
        ),
        canonical_owner="tournament_scheduler.hosting.shared_decision",
        input_source="joint-registration club labels + hosting_responsibility facts",
        verifier_owner="tournament_scheduler.hosting.coverage.shared_registration_facts",
        mutation_providers=("shared host decision action",),
        evidence_projection=("plan.shared_host_decisions", "rules_model shared_host_* decisions"),
        tests=("tests/test_shared_host_decision.py",),
        depends_on=("hosting_age_group_coverage", "hosting_responsibility"),
    ),
    RuleEntry(
        id="operator_waiver",
        classification=OPERATOR_DECISION,
        meaning=(
            "An authorized operator may explicitly waive a classified hard planning rule for a "
            "precise scope. The planner/agent may suggest but never create or broaden a waiver; "
            "waived violations stay visible and downgrade publication readiness."
        ),
        canonical_owner="tournament_scheduler.season.waivers",
        input_source="canonical operator waiver records",
        verifier_owner="tournament_scheduler.planning.contract.verify_candidate",
        mutation_providers=("waiver create/revoke",),
        evidence_projection=("verify_candidate.waived_violations", "publication_readiness operator_waivers"),
        tests=("tests/test_operator_waivers.py",),
        finding_codes=("operator_waivers",),
    ),
    RuleEntry(
        id="operator_accepted_participation_deviation",
        classification=OPERATOR_DECISION,
        meaning=(
            "An operator may deliberately live with a bounded participation deviation. The "
            "acceptance never changes the target or the schedule, is bound to the deviation "
            "scope/magnitude and becomes stale when the target changes or the deviation worsens."
        ),
        canonical_owner="tournament_scheduler.participation.targets",
        input_source="canonical decisions.json operator acceptances",
        verifier_owner="tournament_scheduler.participation.targets.evidence_covers_deviation",
        evidence_projection=("season findings", "participation avoidability classification"),
        tests=("tests/test_participation_targets.py", "tests/test_season_maintenance.py"),
    ),
    RuleEntry(
        id="canonical_move_preconditions",
        classification=OPERATOR_DECISION,
        meaning=(
            "A canonical move requires a known, active tournament and a valid placement "
            "inside the planning window. Crossing the planning half requires explicit "
            "operator permission. Read-only diagnostic collection cannot grant that permission."
        ),
        canonical_owner="tournament_scheduler.application.canonical_season.move_construction",
        input_source="canonical tournament + requested placement + explicit move permissions",
        mutation_providers=("season move", "season batch"),
        evidence_projection=("season move --dry-run", "season slot-candidates"),
        tests=("tests/test_slot_candidates.py", "tests/test_canonical_batch_maintenance.py"),
        finding_codes=("crosses_planning_half", "move_precondition"),
    ),
    RuleEntry(
        id="manual_placement_opt_in",
        classification=OPERATOR_DECISION,
        meaning=(
            "An automatic canonical mutation may not newly introduce a fixed-busy, manual/untrusted-calendar "
            "or host-confirmation placement. Only an operator exception for that exact placement, naming the "
            "overridden rules, reason and source, authorizes it; it is never inherited by another placement "
            "and is not a booking confirmation."
        ),
        canonical_owner="tournament_scheduler.season.acceptability",
        input_source="current canonical baseline + candidate placements + recorded or supplied placement exceptions",
        verifier_owner="tournament_scheduler.season.acceptability",
        evidence_projection=("operational_acceptable / required_placement_exceptions", "season audit-placements"),
        tests=("tests/test_operational_acceptability.py", "tests/test_placement_exceptions.py"),
        finding_codes=("manual_placement",),
    ),
    RuleEntry(
        id="guest_slot_reservation",
        classification=OPERATOR_DECISION,
        meaning="The operator reserves guest places as intent; the selection among legal alternatives is recorded as a decision.",
        canonical_owner="tournament_scheduler.shape.guest_slots",
        input_source="operator guest intent + season guest-candidates",
        verifier_owner="tournament_scheduler.planning.contract.verify_candidate",
        mutation_providers=("guest-reserve", "guest-fill", "guest-release"),
        evidence_projection=("season guest-report", "season_plan.html"),
        tests=("tests/test_guest_slots.py",),
    ),
    RuleEntry(
        id="season_quality_baseline",
        classification=OPERATOR_DECISION,
        meaning=(
            "An operator may accept the current set and severity of non-hard findings as the "
            "season's regression reference. The baseline records stable finding ids and "
            "measurements (never aggregate counts alone), so later maintenance classifies fresh "
            "findings as known/improved/resolved/regressed/new. It never suppresses hard "
            "verification failures and never changes the schedule."
        ),
        canonical_owner="tournament_scheduler.season.accepted_baseline",
        input_source="canonical decisions.json season baseline + fresh season findings",
        verifier_owner="tournament_scheduler.planning.contract.verify_candidate",
        mutation_providers=(
            "season baseline create",
            "season baseline advance",
            "season baseline replace",
        ),
        evidence_projection=(
            "season findings baseline comparison",
            "season/<season>/decisions.json season_baseline",
            "export/evidence_bundle.json season_baseline",
        ),
        tests=("tests/test_season_baseline.py",),
    ),
    RuleEntry(
        id="operator_banned_date",
        classification=OPERATOR_DECISION,
        meaning="The operator may ban a global date as unusable for every tournament; the ban is durable policy, not a one-off.",
        canonical_owner="tournament_scheduler.season.banned_dates",
        input_source="canonical decisions.json banned dates",
        mutation_providers=("season ban-date", "season unban-date"),
        evidence_projection=("season banned-dates --json",),
        tests=("tests/test_canonical_banned_dates.py",),
    ),
    RuleEntry(
        id="operator_holiday_date_exception",
        classification=OPERATOR_DECISION,
        meaning=(
            "The operator may allow one date that is excluded only by the derived holiday/date policy; "
            "the exception does not override explicit banned dates."
        ),
        canonical_owner="tournament_scheduler.season.holiday_exceptions",
        input_source="canonical decisions.json holiday_date_exceptions",
        mutation_providers=("season allow-holiday-date", "season disallow-holiday-date"),
        evidence_projection=("season holiday-date-exceptions --json",),
        tests=("tests/test_holiday_date_policy.py",),
    ),
    RuleEntry(
        id="operator_ice_time_override",
        classification=OPERATOR_DECISION,
        meaning=(
            "The operator may bind a host-confirmed per-tournament occupied duration that differs "
            "from the age-group default. Direct manual overrides are explicit, revision-bound and "
            "may not go below the actual-round format minimum or governing booking floor. An "
            "accepted authoritative calendar association may also bind the source event's exact "
            "interval first and surface any format/governing feasibility concern separately."
        ),
        canonical_owner="tournament_scheduler.season.ice_time_overrides",
        input_source="canonical decisions.json ice_time_minutes_overrides",
        mutation_providers=("season set-ice-time-minutes", "season clear-ice-time-minutes"),
        evidence_projection=("season ice-time-overrides --json",),
        tests=("tests/test_ice_time_overrides.py",),
    ),
)


# ---------------------------------------------------------------------------
# Fact / evidence semantics
# ---------------------------------------------------------------------------

_EVIDENCE: tuple[RuleEntry, ...] = (
    RuleEntry(
        id="calendar_source_trust",
        classification=FACT_EVIDENCE_SEMANTIC,
        meaning=(
            "A per-club calendar is only trustworthy when the configured source produced usable "
            "evidence this run. A 'known' status does not prove every candidate time is free; "
            "an untrusted calendar, or a day that a trusted calendar was not completely read for, yields "
            "manual placement, never a silent pass."
        ),
        canonical_owner="tournament_scheduler.pipeline.source_health",
        input_source="Stage 2 source/calendar evidence + cache provenance",
        verifier_owner="tournament_scheduler.booking.calendar_date_support",
        evidence_projection=("club_calendar_status", "manual_calendar_placements", "rules_model calendar_trust_by_host"),
        tests=("tests/test_source_health.py", "tests/test_calendar_availability.py"),
        finding_codes=("manual_calendar_placements",),
    ),
    RuleEntry(
        id="club_venue_profile",
        classification=FACT_EVIDENCE_SEMANTIC,
        meaning=(
            "Durable club-specific venue resource footprints and internal-allocation availability "
            "are validated, evidence-backed repository profiles shared by planning, conflict checking "
            "and booking reconciliation; a club without a profile keeps generic behavior."
        ),
        canonical_owner="tournament_scheduler.clubs.profiles",
        input_source="tournament_scheduler/club_profiles/*.json",
        verifier_owner="tournament_scheduler.booking.ice_resources / tournament_scheduler.booking.calendar_availability",
        evidence_projection=(
            "booking assessment resource_coverage",
            "verify_candidate.club_controlled_available_allocations_used",
        ),
        tests=(
            "tests/test_club_profiles.py",
            "tests/test_ice_resource_assessment.py",
            "tests/test_sandefjord_allocation.py",
        ),
    ),
    RuleEntry(
        id="calendar_interval_classification",
        classification=FACT_EVIDENCE_SEMANTIC,
        meaning=(
            "A host's calendar interval is classified fixed_busy (hard external conflict), "
            "movable_busy (host-controlled, requires host confirmation), club_controlled_available "
            "(profile-authorized internal allocation, not scraper-proven free), or unclassified. The "
            "classification is policy evidence, not a scheduling rule in itself. A promoted season may also carry an explicit event-to-tournament booking association overlay that makes one fixed event non-conflicting only for the associated tournament while that event still covers the tournament's current canonical occupied interval."
        ),
        canonical_owner="tournament_scheduler.booking.calendar_availability / tournament_scheduler.booking.calendar_bookings",
        input_source="configured club profiles + stage-2 calendar intervals + decisions.json calendar_booking_associations",
        verifier_owner="tournament_scheduler.planning.contract.external_calendar_conflict",
        mutation_providers=("tournament_scheduler.repair.movable_capacity", "tournament_scheduler.application.canonical_season.calendars.associations.confirm_calendar_booking"),
        evidence_projection=("movable_allocations_used", "club_controlled_available_allocations_used", "manual_external_conflict_placements", "calendar_booking_associations"),
        tests=("tests/test_calendar_availability.py", "tests/test_movable_capacity_repair.py", "tests/test_approval_lifecycle.py"),
        finding_codes=(
            "external_calendar_conflicts",
            "manual_external_conflict_placements",
            "movable_host_confirmation_required",
            "movable_capacity_opportunity",
            "duplicate_calendar_booking_association",
            "stale_calendar_booking_association",
        ),
    ),
    RuleEntry(
        id="club_pool_classification",
        classification=FACT_EVIDENCE_SEMANTIC,
        meaning=(
            "For each club x age group x scope, the registered teams' aggregate target/actual is "
            "classified as complete / intra_club_distribution / minor|material_club_pool_shortfall "
            "/ single_team_deviation / over_target. The classification is the single source of "
            "truth for whether a residual is a genuine player-pool shortage."
        ),
        canonical_owner="tournament_scheduler.participation.targets",
        input_source="planning_problem club pools + candidate participations",
        evidence_projection=("verify_candidate.participation_club_pools", "rules_model club_participation_fairness"),
        tests=("tests/test_participation_targets.py",),
    ),
    RuleEntry(
        id="search_coverage_evidence",
        classification=FACT_EVIDENCE_SEMANTIC,
        meaning=(
            "A bounded repair/search result records what was actually tried: option_available, "
            "search_incomplete, bounded_search_exhausted, proven_infeasible or inapplicable, "
            "bound to a search capability/version. Zero options means only that this search "
            "found none, never proof of global infeasibility."
        ),
        canonical_owner="tournament_scheduler.repair.capability",
        input_source="repair/search provider run results",
        evidence_projection=("season findings search_coverage", "stage3 converge coverage"),
        tests=("tests/test_search_neighborhood_repair.py",),
        finding_codes=("bounded_search_exhausted", "proven_infeasible", "search_incomplete"),
    ),
    RuleEntry(
        id="approval_lifecycle",
        classification=FACT_EVIDENCE_SEMANTIC,
        meaning=(
            "Operator approvals/locks live in decisions.json separately from schedule facts. A "
            "changed placement fingerprint becomes a stale approval whose lock is dropped; a "
            "participant-locked approval also stales when its roster/game structure changes. An "
            "approval whose tournament is gone becomes orphaned. Both require re-review."
        ),
        canonical_owner="tournament_scheduler.season.baseline_overlay",
        input_source="canonical decisions.json approvals",
        evidence_projection=("verify_candidate.stale_approvals", "verify_candidate.orphaned_approvals"),
        tests=("tests/test_approval_lifecycle.py", "tests/test_canonical_baseline.py"),
        verifier_codes=("stale_approval", "orphaned_approval"),
        finding_codes=("stale_approvals", "orphaned_approvals"),
    ),
    RuleEntry(
        id="verification_completeness",
        classification=FACT_EVIDENCE_SEMANTIC,
        meaning=(
            "Verification reports which checks were skipped because their required input was "
            "unavailable. An incomplete verification is never a pass."
        ),
        canonical_owner="tournament_scheduler.planning.contract",
        input_source="available planning problem fields",
        evidence_projection=("verify_candidate.skipped", "publication_readiness incomplete_verification"),
        tests=("tests/test_planning_contract.py",),
        finding_codes=("incomplete_verification",),
    ),
)


RULE_CATALOG: tuple[RuleEntry, ...] = _HARD + _OBLIGATIONS + _SOFT + _DECISIONS + _EVIDENCE

CATALOG_BY_ID: dict[str, RuleEntry] = {entry.id: entry for entry in RULE_CATALOG}

# Link the per-run Rules ("Regler") model entries to their catalog identity.
# The Rules model remains the per-run *result* projection; this mapping lets its
# renderer reuse the one catalog instead of maintaining a second semantic list.
# ``metric_`` prefixes are stripped before lookup.
RULES_MODEL_ID_TO_RULE_ID: dict[str, str] = {
    "arena_day_collisions": "arena_interval_non_overlap",
    "age_group_exact_match": "team_age_group_exact",
    "no_same_date_double_participation": "team_unique_per_date",
    "date_within_planning_window": "date_within_window",
    "holiday_dates_not_used": "holiday_date_admissible",
    "banned_dates_not_used": "banned_dates_not_used",
    "excluded_host_clubs_not_used": "excluded_host_club_not_used",
    "locked_dates_preserved": "locked_date_preserved",
    "pinned_tournaments_preserved": "pinned_tournament_preserved",
    "calendar_trust_by_host": "calendar_source_trust",
    "registered_teams_only": "registered_teams_only",
    "tournament_capacity": "tournament_capacity",
    "hosting_deviation": "hosting_proportional_balance",
    "hosting_obligation_coverage": "hosting_age_group_coverage",
    "tournament_placement_shortfall": "tournament_placement_obligation",
    "external_calendar_conflicts": "calendar_interval_classification",
    "participation_target_deviation": "participation_target",
    "participation_shortfalls": "participation_target",
    "participation_targets_by_age_group": "participation_target",
    "club_participation_fairness": "intra_club_participation_distribution",
    "pairwise_matchups": "opponent_repetition",
    "opponent_diversity": "opponent_repetition",
    "team_temporal_coverage": "temporal_coverage",
    "travel_distance": "travel_distance",
    "same_weekend_club_load": "temporal_spacing",
    "consecutive_weekend_club_load": "temporal_spacing",
}


def catalog_id_for_rules_model_entry(entry_id: str) -> str | None:
    """Return the catalog rule ID for a per-run Rules-model entry id, if known."""
    key = entry_id[7:] if entry_id.startswith("metric_") else entry_id
    return RULES_MODEL_ID_TO_RULE_ID.get(key)


def rule_semantics(rule_id: str) -> dict[str, Any] | None:
    """Return the canonical, render-ready semantics for one catalog ID.

    This is the projection the Rules/audit surfaces consume so their semantic
    labels (classification, meaning, owner, precedence) are derived from the
    one catalog instead of a hand-maintained parallel list. Run-specific
    results (status, ``ok``, detail rows) remain owned by the per-run model.
    """
    entry = CATALOG_BY_ID.get(rule_id)
    if entry is None:
        return None
    return {
        "id": entry.id,
        "classification": entry.classification,
        "classification_label": CLASSIFICATION_LABELS.get(entry.classification, entry.classification),
        "meaning": entry.meaning,
        "canonical_owner": entry.canonical_owner,
        "status": entry.status,
        "waivable": entry.waivable,
        "precedes": list(entry.precedes),
        "depends_on": list(entry.depends_on),
    }


def rules_model_semantics(entry_id: str) -> dict[str, Any] | None:
    """Canonical semantics for a per-run Rules-model entry id, if registered."""
    rule_id = catalog_id_for_rules_model_entry(entry_id)
    if rule_id is None:
        return None
    return rule_semantics(rule_id)


def active_catalog_references() -> tuple[dict[str, Any], ...]:
    """Every active catalog entry projected for reference rendering."""
    references: list[dict[str, Any]] = []
    for entry in RULE_CATALOG:
        if entry.status != STATUS_ACTIVE:
            continue
        semantics = rule_semantics(entry.id)
        if semantics is not None:
            references.append(semantics)
    return tuple(references)


def entries_by_classification(classification: str) -> tuple[RuleEntry, ...]:
    """Return every catalog entry of one primary *classification*."""
    return tuple(entry for entry in RULE_CATALOG if entry.classification == classification)


def rule_id_for_verifier_code(code: str) -> str | None:
    """Map a verifier/publication violation *code* to its stable catalog ID."""
    for entry in RULE_CATALOG:
        if code in entry.verifier_codes:
            return entry.id
    return None


def rule_id_for_finding_code(code: str) -> str | None:
    """Map a finding/search coverage code to its stable catalog ID."""
    for entry in RULE_CATALOG:
        if code in entry.finding_codes:
            return entry.id
    return None


def convergence_direction_for_finding_code(code: str) -> str | None:
    """Return the registered convergence direction for one finding code, if any."""
    for entry in RULE_CATALOG:
        for finding_code, direction in entry.convergence_directions:
            if finding_code == code:
                return direction
    return None


def rule_id_for_score_path(path: str) -> str | None:
    """Map a ``score_candidate`` score path to its stable catalog objective ID."""
    for entry in RULE_CATALOG:
        if path in entry.score_paths:
            return entry.id
    return None


def rule_id_for_regression_code(code: str) -> str | None:
    """Map an adoption-regression code to the catalog rule whose tier governs it."""
    for entry in RULE_CATALOG:
        if code in entry.regression_codes:
            return entry.id
    return None


def rule_id_for_comparison_code(code: str) -> str | None:
    """Map any code a schedule preview or comparison may report to its catalog rule."""
    for entry in RULE_CATALOG:
        if code in entry.comparison_codes:
            return entry.id
    return rule_id_for_regression_code(code) or rule_id_for_verifier_code(code) or rule_id_for_finding_code(code)


def priority_tier_for_rule(rule_id: str) -> int:
    """Return the canonical priority tier for one catalog rule.

    An explicit ``priority_tier`` wins; otherwise the tier follows the rule's
    classification. Unknown IDs resolve to the lowest tier, never a fabricated
    higher one.
    """
    entry = CATALOG_BY_ID.get(rule_id)
    if entry is None:
        return TIER_SOFT
    if entry.priority_tier is not None:
        return entry.priority_tier
    return _DEFAULT_TIER_BY_CLASSIFICATION.get(entry.classification, TIER_SOFT)


def priority_tier_for_regression(code: str) -> int | None:
    """Return the tier of the rule that owns an adoption-regression code, if registered."""
    rule_id = rule_id_for_regression_code(code)
    return None if rule_id is None else priority_tier_for_rule(rule_id)


def annotate_findings(findings: list[dict[str, Any]]) -> None:
    """Attach the stable ``rule_id`` to each finding dict in place.

    Called at the season-findings projection boundary only. A finding code is
    resolved first as a finding code and then as a verifier code, so a finding
    that re-surfaces a raw verifier violation keeps the same identity as the
    violation it came from. Internal helper code does not need to know the
    full catalog; identity belongs at the semantic/application boundary.
    """
    for finding in findings:
        if not isinstance(finding, dict):
            continue
        if finding.get("rule_id"):
            continue
        code = finding.get("code")
        if not isinstance(code, str):
            continue
        rule_id = rule_id_for_finding_code(code) or rule_id_for_verifier_code(code)
        if rule_id:
            finding["rule_id"] = rule_id


def annotate_violations(violations: list[dict[str, Any]]) -> None:
    """Attach the stable ``rule_id`` to each violation dict in place.

    Called at the canonical verifier boundary only. Internal helper code does
    not need to know the full catalog; identity belongs at the semantic/
    application boundary.
    """
    for violation in violations:
        if not isinstance(violation, dict):
            continue
        code = violation.get("code")
        if not isinstance(code, str):
            continue
        rule_id = rule_id_for_verifier_code(code)
        if rule_id and "rule_id" not in violation:
            violation["rule_id"] = rule_id


# ---------------------------------------------------------------------------
# Precedence
# ---------------------------------------------------------------------------


def precedence_pairs() -> tuple[tuple[str, str], ...]:
    """Return ``(higher_priority_id, lower_priority_id)`` pairs declared by ``precedes``."""
    return tuple(
        (entry.id, lower)
        for entry in RULE_CATALOG
        for lower in entry.precedes
    )


def outranks(higher: str, lower: str) -> bool:
    """True when *higher* transitively precedes *lower* in the catalog.

    This is intentionally a tiny transitive check over declared edges, not a
    rule engine: a caller that must not trade a higher-priority obligation for
    a lower-priority metric can use it as a guard, while the actual decisions
    stay in the deterministic code that owns each rule.
    """
    visited: set[str] = set()
    pending = [higher]
    while pending:
        current = pending.pop()
        if current == lower:
            return True
        if current in visited:
            continue
        visited.add(current)
        entry = CATALOG_BY_ID.get(current)
        if entry is None:
            continue
        pending.extend(entry.precedes)
    return False


# ---------------------------------------------------------------------------
# Validation (consumed by tests/test_rule_catalog.py)
# ---------------------------------------------------------------------------


def _importable_attribute(dotted: str) -> bool:
    """True when *dotted* names an importable module or an attribute of one."""
    try:
        importlib.import_module(dotted)
        return True
    except ImportError:
        module_name, _, attribute = dotted.rpartition(".")
    try:
        return hasattr(importlib.import_module(module_name), attribute)
    except (ImportError, ValueError):
        return False


def _owners_importable(owners: str) -> bool:
    """Check an owner field; one split between two modules is written ``a / b``."""
    return all(_importable_attribute(owner) for owner in owners.split(" / "))


def validate_catalog(repo_root: Path | None = None) -> list[str]:
    """Return a list of conformance problems (empty when the catalog is sound).

    Checks duplicate/invalid identity, unknown classifications/statuses,
    dangling precedence references, precedence cycles, unimportable owners and
    missing test references.
    """
    problems: list[str] = []
    root = repo_root or Path(__file__).resolve().parent.parent

    seen: dict[str, RuleEntry] = {}
    for entry in RULE_CATALOG:
        if entry.id in seen:
            problems.append(f"duplicate catalog id: {entry.id}")
            continue
        seen[entry.id] = entry
        if entry.classification not in CLASSIFICATIONS:
            problems.append(f"{entry.id}: unknown classification {entry.classification!r}")
        if entry.status not in STATUSES:
            problems.append(f"{entry.id}: unknown status {entry.status!r}")
        if not entry.meaning:
            problems.append(f"{entry.id}: missing meaning")
        if not entry.canonical_owner:
            problems.append(f"{entry.id}: missing canonical owner")
        elif not _owners_importable(entry.canonical_owner):
            problems.append(f"{entry.id}: canonical owner not importable: {entry.canonical_owner}")
        if entry.verifier_owner and not _owners_importable(entry.verifier_owner):
            problems.append(f"{entry.id}: verifier owner not importable: {entry.verifier_owner}")
        for provider in (*entry.mutation_providers, *entry.search_providers):
            if provider.startswith("tournament_scheduler.") and not _importable_attribute(provider):
                problems.append(f"{entry.id}: provider not importable: {provider}")
        if not entry.tests:
            problems.append(f"{entry.id}: no test references")
        for test_path in entry.tests:
            if not (root / test_path).exists():
                problems.append(f"{entry.id}: missing test reference: {test_path}")

    # Duplicate verifier-code registration would let two rules claim one code.
    code_owner: dict[str, str] = {}
    for entry in RULE_CATALOG:
        for code in entry.verifier_codes:
            if code in code_owner and code_owner[code] != entry.id:
                problems.append(
                    f"verifier code {code!r} registered by both {code_owner[code]} and {entry.id}"
                )
            code_owner[code] = entry.id

    # A regression code must have exactly one owning rule, and an explicit tier
    # must be a known tier that the classification can carry.
    regression_owner: dict[str, str] = {}
    for entry in RULE_CATALOG:
        for code in entry.regression_codes:
            if code in regression_owner and regression_owner[code] != entry.id:
                problems.append(
                    f"regression code {code!r} registered by both {regression_owner[code]} and {entry.id}"
                )
            regression_owner[code] = entry.id
        if entry.priority_tier is not None:
            required = _TIER_CLASSIFICATION_REQUIREMENT.get(entry.priority_tier)
            if required is None:
                problems.append(f"{entry.id}: unknown priority tier {entry.priority_tier!r}")
            elif entry.classification != required:
                problems.append(
                    f"{entry.id}: priority tier {entry.priority_tier} requires classification {required!r}"
                )

    # A finding code may carry at most one convergence direction across the whole
    # catalog (a second pair for the same code is an error even within one entry),
    # and only on the rule that registers that finding code.
    direction_owner: dict[str, str] = {}
    for entry in RULE_CATALOG:
        for finding_code, _direction in entry.convergence_directions:
            if finding_code not in entry.finding_codes:
                problems.append(
                    f"{entry.id}: convergence direction for {finding_code!r} requires it as a finding code"
                )
            if finding_code in direction_owner:
                problems.append(
                    f"convergence direction for {finding_code!r} declared more than once "
                    f"(first by {direction_owner[finding_code]}, again by {entry.id})"
                )
            direction_owner[finding_code] = entry.id

    # Evidence category names are the audit's identity space; each may be declared once.
    evidence_names = [category.name for category in EVIDENCE_CATEGORIES]
    for name in sorted({name for name in evidence_names if evidence_names.count(name) > 1}):
        problems.append(f"evidence category {name!r} is declared more than once")

    # Precedence / dependency references must exist and precedence must be acyclic.
    for entry in RULE_CATALOG:
        for reference in (*entry.precedes, *entry.depends_on):
            if reference not in CATALOG_BY_ID:
                problems.append(f"{entry.id}: unknown precedence/dependency reference {reference!r}")
            if reference == entry.id:
                problems.append(f"{entry.id}: references itself in precedence/dependency")

    for entry in RULE_CATALOG:
        for lower in entry.precedes:
            if lower in CATALOG_BY_ID and outranks(lower, entry.id):
                problems.append(f"precedence cycle between {entry.id} and {lower}")

    # Rules-model linkage must point at registered catalog IDs.
    for model_id, rule_id in RULES_MODEL_ID_TO_RULE_ID.items():
        if rule_id not in CATALOG_BY_ID:
            problems.append(f"rules-model id {model_id!r} maps to unknown rule {rule_id!r}")

    return problems
