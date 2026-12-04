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
_SUCCESS_STATUSES = {"safe_to_apply"}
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
    # A lock turns an otherwise clean verdict into blocked-with-only-the-lock;
    # any other state, including no_change or unevaluated gates, is not success.
    status = str(move_verdict.get("status") or "")
    # An unchanged placement has no candidate to evaluate; that is its own answer.
    unevaluated = [] if status == "no_change" else [
        gate for gate in _MOVE_GATES if gate not in (move_verdict.get("checks") or {})
    ]
    clean = not hard_move_blockers and not unevaluated
    explicit_success = status in _SUCCESS_STATUSES or (requires_unapprove and status == "blocked")
    if not clean or not explicit_success:
        if clean and not blockers:
            blockers.append(f"move_status_{status or 'unknown'}")
        if unevaluated and "move_precondition" not in blockers:
            blockers.append("gates_not_evaluated")
    feasible = not blockers and clean and explicit_success
    applicable = feasible and not requires_unapprove and bool(move_verdict.get("applicable"))
    return {
        "status": (FEASIBLE_AFTER_UNAPPROVE if requires_unapprove else FEASIBLE) if feasible else BLOCKED,
        "feasible": feasible,
        "applicable": applicable,
        "requires_unapprove": requires_unapprove,
        "blockers": blockers,
    }
