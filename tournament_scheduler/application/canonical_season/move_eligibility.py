"""Per-tournament eligibility diagnostics for read-only move discovery.

Two different questions are kept apart:

* evaluation eligibility: can discovery search and preview this tournament?
  A placement lock does not stop this (previews are read-only); a cancelled
  tournament or one with no configured duration does.
* application eligibility: could a move be applied now? A placement lock or
  cancellation says no. Approval status alone does not, and a participant-only
  lock does not, because a move leaves the roster unchanged.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from tournament_scheduler.season.baseline_overlay import resolve_approval

CANCELLED = "cancelled"
NO_DURATION = "no_duration_configured"
PLACEMENT_LOCKED = "placement_locked"


def tournament_diagnostic(
    tournament: Mapping[str, Any],
    decision_record: Mapping[str, Any] | None,
    *,
    duration_minutes: int,
) -> dict[str, Any]:
    cancelled = bool(tournament.get("cancelled"))
    resolved = resolve_approval(dict(decision_record or {}), dict(tournament))
    evaluation_blockers: list[str] = []
    application_blockers: list[str] = []
    if cancelled:
        evaluation_blockers.append(CANCELLED)
        application_blockers.append(CANCELLED)
    elif duration_minutes <= 0:
        # A zero duration would make the free-ice check vacuous.
        evaluation_blockers.append(NO_DURATION)
    if resolved["placement_locked"] and not cancelled:
        application_blockers.append(PLACEMENT_LOCKED)
    return {
        "tournament_id": str(tournament.get("id") or ""),
        "approval_status": str(resolved["status"]),
        "placement_locked": bool(resolved["placement_locked"]),
        "participants_locked": bool(resolved.get("participants_locked")),
        "evaluable": not evaluation_blockers,
        "evaluation_blockers": evaluation_blockers,
        "immediately_applicable": not application_blockers,
        "application_blockers": application_blockers,
    }


def reason_counts(diagnostics: Sequence[Mapping[str, Any]], key: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in diagnostics:
        for reason in item[key]:
            counts[reason] = counts.get(reason, 0) + 1
    return dict(sorted(counts.items()))


def no_applicable_reason(
    diagnostics: Sequence[Mapping[str, Any]],
    candidates: Sequence[Mapping[str, Any]],
    *,
    complete: bool = True,
) -> str | None:
    """Why nothing in the result is immediately applicable, or None if something is.

    ``complete`` is False when the search truncated, so absence is not exhaustive.
    """

    if any(item["safe_to_apply"] for item in candidates):
        return None
    evaluable = [item for item in diagnostics if item["evaluable"]]
    if not evaluable:
        return "no_evaluable_tournaments"
    if all(not item["immediately_applicable"] for item in evaluable):
        return "all_evaluated_tournaments_placement_locked"
    if not complete:
        # The evaluation budget ran out: unevaluated slots may still pass, so
        # this must not read as "no candidate passes".
        return "none_applicable_within_evaluation_budget"
    if not candidates:
        return "no_candidate_slots"
    return "no_candidate_passes_gates"
