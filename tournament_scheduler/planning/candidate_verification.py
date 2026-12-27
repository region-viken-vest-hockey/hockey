"""Judge a candidate against the hard planning requirements."""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional

from tournament_scheduler.participation.finished_periods import last_playable_dates, with_last_playable_date
from tournament_scheduler.planning.candidate_facts import (
    SeasonFacts,
    read_season_facts,
    season_split,
    tournament_ids_by_team,
)
from tournament_scheduler.planning.candidate_findings import Findings
from tournament_scheduler.planning.candidate_hosting_evidence import hosting_evidence, placements_without_calendar_evidence
from tournament_scheduler.planning.candidate_ice_checks import IceUse, check_ice_use
from tournament_scheduler.planning.candidate_identity import _duplicate_labels, _parse_date
from tournament_scheduler.planning.candidate_participation_checks import (
    check_hard_maximum,
    evaluate_candidate_participation,
    manual_participation_placements,
)
from tournament_scheduler.planning.candidate_roster_checks import check_rosters
from tournament_scheduler.planning.candidate_tournament_checks import check_tournament
from tournament_scheduler.planning.date_policy import problem_forbidden_dates
from tournament_scheduler.rules.catalog import annotate_violations
from tournament_scheduler.season.baseline_overlay import (
    verify_canonical_locks as _verify_canonical_locks,
)
from tournament_scheduler.season.completed_tournaments import verify_no_new_completed_dates
from tournament_scheduler.shape.guest_slots import guest_reservation_integrity_violations
from tournament_scheduler.shape.identity import validate_tournament_identity


def verify_candidate(
    candidate: Mapping[str, Any],
    problem: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Deterministically check *candidate* against hard planning requirements.

    Does not depend on an LLM or on ``SeasonPlanner`` internals — only on
    the stable candidate/problem contracts. When *problem* is omitted,
    only self-consistency checks are run (duplicate participation, arena
    double-booking, tournament roster sanity); checks that need the
    original planning inputs (registered teams, calendar validity,
    participation targets, manual restrictions) are skipped and reported
    as such.
    """
    findings = Findings()
    tournaments = [t for t in candidate.get("tournaments", []) if not t.get("cancelled")]
    findings.violations.extend(validate_tournament_identity(candidate))
    # A reserved guest place is first-class capacity; a plan whose filled/open
    # lifecycle records no longer match its guest participants changed the
    # reservation outside reserve/fill/release and must not verify as valid.
    findings.violations.extend(guest_reservation_integrity_violations(tournaments))
    duplicate_labels = _duplicate_labels(tournaments)
    rest_rounds = check_rosters(
        tournaments, duplicate_labels, findings, registered_pool_known=problem is not None
    )
    if problem is None:
        annotate_violations(findings.violations)
        return _without_problem(findings)

    facts = read_season_facts(problem)
    ice_use = check_ice_use(candidate, facts, findings)
    input_constrained_shapes: List[Dict[str, Any]] = []
    for t in tournaments:
        t_date = _parse_date(t.get("date"))
        if t_date is None:
            continue
        shape = check_tournament(t, t_date, rest_rounds.get(t.get("id", "?"), 0), duplicate_labels, facts, findings)
        if shape is not None:
            input_constrained_shapes.append(shape)
    _check_required_tournaments(candidate, tournaments, facts, findings)

    participation = evaluate_candidate_participation(candidate, problem)
    split_date = season_split(problem, tournaments, (facts.window_start, facts.window_end))
    waived_violations = check_hard_maximum(
        participation, problem, tournament_ids_by_team(tournaments, split_date), findings
    )
    annotate_violations(findings.violations)
    annotate_violations(waived_violations)
    return {
        "ok": not findings.violations,
        "violations": findings.violations,
        # Kept apart from the violations: an operator waiver never blocks an
        # export, but it must stay visible in the audit.
        "waived_violations": waived_violations,
        "skipped": [],
        **_ice_evidence(ice_use),
        # A candidate-borne ``calendar_interpretations`` overlay is reported
        # separately so the audit can tell a controller-inferred movable
        # interval apart from a configured or confirmed-free fact. The full
        # ambiguous-event list is deliberately NOT rebuilt here: this runs on
        # every candidate verification, and normalization already exposes it
        # once via ``planning_problem.unclassified_calendar_events``.
        "calendar_interpretations_used": [
            dict(entry)
            for entry in (candidate.get("calendar_interpretations") or [])
            if isinstance(entry, Mapping)
        ],
        **hosting_evidence(problem, tournaments),
        "manual_calendar_placements": placements_without_calendar_evidence(problem, tournaments),
        "manual_external_conflict_placements": ice_use.external_conflicts,
        "manual_participation_placements": with_last_playable_date(
            manual_participation_placements(participation, problem, duplicate_labels),
            last_playable_dates(
                (facts.window_start, facts.window_end), problem_forbidden_dates(problem), split_date, tournaments
            ),
        ),
        "participation_deviations": participation.deviations,
        "participation_metrics": participation.metrics,
        # Club x age-group x scope player-pool aggregation (classification +
        # exact team distribution) and the unresolved subset, exposed as
        # first-class deterministic facts for the audit/objective layers.
        "participation_club_pools": participation.club_pools,
        "participation_club_pool_shortfalls": participation.club_pool_shortfalls,
        "input_constrained_shapes": input_constrained_shapes,
        **_approval_diagnostics(problem),
    }


def _without_problem(findings: Findings) -> Dict[str, Any]:
    """The result when only the candidate itself could be checked."""
    return {
        "ok": not findings.violations,
        "violations": findings.violations,
        "skipped": [
            "registered_teams",
            "valid_slot_window",
            "tournament_capacity",
            "participation_targets",
            "manual_restrictions",
            "calendar_validity",
            "arena_interval_conflicts",
            "external_calendar_conflicts",
        ],
        **_ice_evidence(IceUse()),
        "calendar_interpretations_used": [],
        "unresolved_hosting_obligations": [],
        "manual_calendar_placements": [],
        "manual_external_conflict_placements": [],
        "manual_participation_placements": [],
        "participation_deviations": [],
        "participation_metrics": {},
        "participation_club_pools": [],
        "participation_club_pool_shortfalls": [],
        "input_constrained_shapes": [],
        **_approval_diagnostics({}),
    }


def _ice_evidence(ice_use: IceUse) -> Dict[str, Any]:
    return {
        "club_controlled_allocations_used": ice_use.movable,
        "movable_allocations_used": ice_use.movable,
        "club_controlled_available_allocations_used": ice_use.club_controlled,
    }


def _approval_diagnostics(problem: Mapping[str, Any]) -> Dict[str, Any]:
    """Approvals that no longer match their tournament.

    The plan can still be valid, but a stale approval must never look like an approved placement,
    and publication readiness asks for a new review.
    """
    baseline = problem.get("canonical_baseline") or {}
    return {
        name: [dict(entry) for entry in (baseline.get(name) or [])]
        for name in ("stale_approvals", "orphaned_approvals")
    }


def _check_required_tournaments(
    candidate: Mapping[str, Any], tournaments: List[Dict[str, Any]], facts: SeasonFacts, findings: Findings,
) -> None:
    """Dates and tournaments that an operator locked must still be in the candidate."""
    manual = facts.of("manual_adjustments")
    scheduled_dates = {_parse_date(t.get("date")) for t in tournaments}
    for locked in {_parse_date(d) for d in manual.get("locked_dates", [])}:
        if locked and locked not in scheduled_dates:
            findings.violate("locked_date_missing", f"Locked date {locked.isoformat()} has no scheduled tournament")

    candidate_ids = {t.get("id") for t in candidate.get("tournaments", [])}
    for pinned in set(manual.get("pinned_tournament_ids", [])):
        if pinned not in candidate_ids:
            findings.violate("pinned_tournament_missing", f"Pinned tournament {pinned!r} is missing from the candidate")

    # Canonical baseline locks (see season/baseline_overlay.py): a tournament an
    # operator approved/booked on a promoted season is a hard-preserve
    # constraint, not a soft preference. This is a no-op for a from-scratch
    # plan whose problem carries no canonical_baseline section.
    baseline = facts.problem.get("canonical_baseline")
    for lock_violation in (
        *_verify_canonical_locks(baseline, candidate),
        *verify_no_new_completed_dates(baseline, candidate),
    ):
        findings.violate(
            lock_violation["code"],
            lock_violation["message"],
            lock_violation.get("tournament_id"),
        )
