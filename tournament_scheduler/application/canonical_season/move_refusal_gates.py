"""Remaining gate evidence for a move dry-run refused by hard verification.

Hard verification refuses first, which used to hide every later gate. A dry-run
evaluates the same gates the apply path would, on the same candidate, so the
operator sees every failing rule at once. Apply still raises on the first
refusal and writes nothing.
"""

from __future__ import annotations

from typing import Any, Mapping

from tournament_scheduler.season.acceptability import check_operational_acceptability
from tournament_scheduler.season.change_protections import protection_violations
from tournament_scheduler.season.request_constraints import compare_request_constraint_violations


def add_remaining_gates(
    refusal: dict[str, Any],
    schedule: Mapping[str, Any],
    decisions: Mapping[str, Any],
    before_verification: Mapping[str, Any],
    plan: Mapping[str, Any],
    result: Mapping[str, Any],
    move_result: Mapping[str, Any],
    opt_ins: tuple[bool, bool],
) -> dict[str, Any]:
    """Attach the post-verification gate fields and placements to a refused dry-run envelope."""

    allow_manual_placement, allow_host_confirmation = opt_ins
    target = move_result["tournament"]
    protections = protection_violations(plan, decisions)
    constraints = compare_request_constraint_violations(schedule.get("plan") or {}, plan, decisions)
    refusal["move_preview"].update(
        {
            "old_placement": move_result["original_placement"],
            "new_placement": {f: target.get(f) for f in ("date", "arena", "host_club", "start_time")},
            "operational_acceptability": check_operational_acceptability(
                schedule.get("plan") or {},
                before_verification,
                plan,
                result,
                allow_manual_placement=allow_manual_placement,
                allow_host_confirmation=allow_host_confirmation,
            ),
            "existing_change_protection_violations": protections,
            "change_protection_acceptable": not protections,
            "request_constraint_violations": constraints["candidate_violations"],
            "request_constraint_regressions": constraints["regressions"],
            "request_constraint_unchanged_violations": constraints["unchanged"],
            "request_constraint_acceptable": constraints["acceptable"],
        }
    )
    return refusal
