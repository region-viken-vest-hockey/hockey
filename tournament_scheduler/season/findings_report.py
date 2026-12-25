"""The canonical findings report for one in-memory canonical state.

``season findings``, the season baseline and applied-change verification must agree on
what the findings of a canonical state are, so they all build them here. The caller
supplies the state and its maintenance context; nothing is read from or written to disk.
"""

from __future__ import annotations

from typing import Any, Dict, Mapping

from tournament_scheduler.participation.shortages import club_shortages, count_by_avoidability
from tournament_scheduler.planning.contract import verify_candidate
from tournament_scheduler.repair.dispatch import SEASON_MAINTENANCE_SCHEMA_VERSION
from tournament_scheduler.rules.catalog import annotate_findings
from tournament_scheduler.season.finding_resolution import annotate_resolutions, resolution_summary
from tournament_scheduler.season.findings import construct_findings
from tournament_scheduler.season.impact_analysis import _plan_fingerprint
from tournament_scheduler.season.request_constraints import request_constraint_report
from tournament_scheduler.season.state import canonical_state_revision


def findings_report(
    season: str,
    schedule: Mapping[str, Any],
    decisions: Mapping[str, Any],
    plan: Dict[str, Any],
    problem: Dict[str, Any],
) -> Dict[str, Any]:
    """Return stable, revision-bound actionable findings for one canonical state."""

    verification = verify_candidate(plan, problem)
    revision = canonical_state_revision(schedule, decisions)
    # ADR 0005: a source-confirmed accepted booking below the governing planning
    # floor is a durable follow-up finding at the audit boundary, not a
    # new-placement hard violation. Use the same revision-bound classification
    # the export/preflight path applies so findings/audit and export agree.
    from tournament_scheduler.planning.verification import _reclassify_accepted_booking_floor

    accepted_floor_findings, remaining_violations = _reclassify_accepted_booking_floor(
        problem, plan, list(verification.get("violations") or [])
    )
    verification = dict(verification)
    verification["violations"] = remaining_violations
    verification["ok"] = not remaining_violations
    verification["booking_feasibility_warnings"] = accepted_floor_findings
    findings = construct_findings(plan, problem, verification, decisions=decisions)
    from tournament_scheduler.booking.calendar_bookings import association_findings

    findings.extend(association_findings(problem=problem, plan=plan, decisions=decisions))
    annotate_findings(findings)
    annotate_resolutions(findings)
    baseline = decisions.get("season_baseline") or None
    from tournament_scheduler.season.accepted_baseline import compare_findings_to_baseline

    baseline_comparison = compare_findings_to_baseline(baseline, findings)
    # Hard verification is never baselineable: a hard failure must never let a
    # comparison claim the season is safe to advance/accept, regardless of how
    # the non-hard findings compare.
    baseline_comparison["hard_verification_ok"] = bool(verification.get("ok"))
    if not verification.get("ok"):
        baseline_comparison["ok_to_advance"] = False
    counts: Dict[str, int] = {}
    counts_by_rule_id: Dict[str, int] = {}
    for finding in findings:
        counts[finding["code"]] = counts.get(finding["code"], 0) + 1
        rule_id = finding.get("rule_id")
        if rule_id:
            counts_by_rule_id[str(rule_id)] = counts_by_rule_id.get(str(rule_id), 0) + 1
    return {
        "schema_version": SEASON_MAINTENANCE_SCHEMA_VERSION,
        "season": season,
        "revision": revision,
        "candidate_fingerprint": _plan_fingerprint(plan),
        "verification_ok": bool(verification.get("ok")),
        "finding_count": len(findings),
        "counts_by_code": counts,
        "counts_by_rule_id": counts_by_rule_id,
        "findings": findings,
        "resolution_summary": resolution_summary(findings),
        "participation_shortages_by_avoidability": count_by_avoidability(
            club_shortages(verification.get("manual_participation_placements") or [])
        ),
        "baseline_comparison": baseline_comparison,
        "baseline": {
            "active": bool(baseline),
            "created_at": baseline.get("created_at") if isinstance(baseline, Mapping) else None,
            "note": baseline.get("note") if isinstance(baseline, Mapping) else None,
        },
        "request_constraints": _request_constraint_context(plan, decisions),
    }


def _request_constraint_context(
    plan: Mapping[str, Any],
    decisions: Mapping[str, Any],
) -> Dict[str, Any]:
    """Return the active request constraints plus their derived current status."""

    constraints = request_constraint_report(plan, decisions)
    return {
        "active_count": sum(1 for item in constraints if item.get("status") == "active"),
        "unsatisfied_count": sum(
            1
            for item in constraints
            if item.get("status") == "active" and not item.get("satisfied")
        ),
        "constraints": constraints,
    }


__all__ = ["findings_report"]
