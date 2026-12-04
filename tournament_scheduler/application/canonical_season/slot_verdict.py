"""One authoritative verdict per discovered slot.

Discovery-specific blockers (calendar evidence, interval fit, construction
preconditions) and the shared move verdict are combined here, with the move
verdict kept verbatim. A slot is feasible only on an explicit success status:
``feasible`` (could be applied now) or ``feasible_after_unapprove`` (every rule
passes and only an active placement lock stands in the way). ``applicable`` is
the present-tense answer and is never true for a locked tournament.
"""

from __future__ import annotations

from typing import Any, Mapping

FEASIBLE = "feasible"
FEASIBLE_AFTER_UNAPPROVE = "feasible_after_unapprove"
BLOCKED = "blocked"
UNLOCK_BLOCKER = "would_require_unapprove_first"
# The gates the move owner evaluates for every candidate. Hosting/guest gates are
# not part of a single-tournament move and stay listed as not_evaluated upstream.
_MOVE_GATES = ("schedule_acceptable", "consequences_acceptable", "change_protection_acceptable", "request_constraints_acceptable")


def slot_verdict(
    move_verdict: Mapping[str, Any], discovery_reasons: list[Mapping[str, Any]], *, placement_locked: bool = False
) -> dict[str, Any]:
    move_blockers = [str(item) for item in move_verdict.get("blockers") or []]
    # The lock is a fact about the tournament even when a hard failure stopped
    # the move before it could add its own label.
    requires_unapprove = placement_locked or UNLOCK_BLOCKER in move_blockers
    hard_move_blockers = [item for item in move_blockers if item != UNLOCK_BLOCKER]
    blockers = [str(item["code"]) for item in discovery_reasons]
    blockers += [item for item in hard_move_blockers if item not in blockers]
    status = str(move_verdict.get("status") or "")
    checks = move_verdict.get("checks") or {}
    failed = [gate for gate in _MOVE_GATES if gate in checks and checks[gate] is not True]
    not_evaluated = move_verdict.get("not_evaluated") or []
    missing = [gate for gate in _MOVE_GATES if gate not in checks or gate in not_evaluated]
    blockers += [gate for gate in failed if gate not in blockers]
    if status != "no_change" and missing and "move_precondition" not in blockers:
        blockers.append("gates_not_evaluated")
    unconditional = (
        status == "safe_to_apply" and move_verdict.get("applicable") is True
        and not requires_unapprove and not move_blockers
    )
    conditional = (
        status == "blocked" and move_verdict.get("applicable") is False
        and move_blockers == [UNLOCK_BLOCKER]
    )
    explicit_success = unconditional or conditional
    if not explicit_success and not blockers:
        blockers.append(f"move_status_{status or 'unknown'}")
    feasible = not blockers and not missing and explicit_success
    applicable = feasible and unconditional
    return {
        "status": (FEASIBLE_AFTER_UNAPPROVE if requires_unapprove else FEASIBLE) if feasible else BLOCKED,
        "feasible": feasible,
        "applicable": applicable,
        "requires_unapprove": requires_unapprove,
        "blockers": blockers,
    }
