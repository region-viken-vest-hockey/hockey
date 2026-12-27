"""Shared post-verification gate evaluation for one canonical move candidate.

The apply path and the compact dry-run summary evaluate the same gates with the
same function, so the summary can never disagree with what apply would enforce.
Evaluation is separate from refusal handling and persistence: this module only
reads the candidate and returns evidence. The caller decides what to refuse.

``MoveDiagnostics`` is an opt-in collector. It carries the enriched evidence for
the compact summary without touching the legacy dry-run result, whose JSON
(``--verbose``) stays exactly as before.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from tournament_scheduler.planning.derived_state import reconcile_plan_derived_state
from tournament_scheduler.season.change_protections import protection_violations
from tournament_scheduler.season.request_constraints import compare_request_constraint_violations
from tournament_scheduler.season.state import canonical_state_revision

from .moved_start_times import outdated_start_times
from .placement_authorization import evaluate_scoped_placement


@dataclass(frozen=True)
class MoveGates:
    """Evidence from every gate that follows hard verification."""

    operational: dict[str, Any]
    protection_violations: list[dict[str, Any]]
    constraints: dict[str, Any]
    outdated_start_times: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class MoveDiagnostics:
    """Out-of-band evidence a caller may request from ``move_tournament``."""

    changed: bool = False
    old_placement: dict[str, Any] | None = None
    new_placement: dict[str, Any] | None = None
    gates: MoveGates | None = None
    # Opt-in for read-only discovery: record recoverable construction refusals
    # (currently the planning-half guard) instead of raising, so independent
    # failures can be reported together. Apply and ordinary dry-runs never set it.
    collect_preconditions: bool = False
    precondition_refusals: list[dict[str, str]] = field(default_factory=list)

    def record_move(self, move_result: Mapping[str, Any]) -> None:
        """Record the placement change computed for the candidate."""

        self.changed = bool(move_result["changed"])
        self.old_placement = dict(move_result["original_placement"])
        self.new_placement = {
            name: move_result["tournament"].get(name) for name in ("date", "arena", "host_club", "start_time")
        }


def evaluate_move_gates(
    *,
    schedule: Mapping[str, Any],
    decisions: Mapping[str, Any],
    before_verification: Mapping[str, Any],
    plan: dict[str, Any],
    verification: Mapping[str, Any],
    problem: dict[str, Any] | None,
    placement_exceptions: Sequence[Mapping[str, Any]] | None = None,
    actor: str | None = None,
    request_id: str | None = None,
    diagnostics: MoveDiagnostics | None = None,
) -> MoveGates:
    """Evaluate operational acceptability, change protections and request constraints.

    Order matches the apply path: operational acceptability reads the candidate
    as verified, then the candidate's derived state is reconciled in memory
    before protections and constraints are read. Nothing is persisted.

    Only a scoped exception named in this operation or already recorded for this
    exact placement authorizes new no-go work. Read-only discovery never applies
    one, so a slot that needs an exception is always reported as blocked.
    """

    discovery = diagnostics is not None and diagnostics.collect_preconditions
    operational = evaluate_scoped_placement(
        schedule.get("plan") or {},
        before_verification,
        plan,
        verification,
        problem=problem,
        revision=canonical_state_revision(schedule, decisions),
        supplied=placement_exceptions,
        decisions=None if discovery else decisions,
        actor=actor,
        request_id=request_id,
    )
    reconcile_plan_derived_state(plan, verification, problem=problem)
    outdated = outdated_start_times(schedule.get("plan") or {}, plan, decisions)
    left_behind = {item["protection_id"] for item in outdated}
    gates = MoveGates(
        operational=operational,
        protection_violations=[
            item for item in protection_violations(plan, decisions) if item["protection_id"] not in left_behind
        ],
        outdated_start_times=outdated,
        constraints=compare_request_constraint_violations(schedule.get("plan") or {}, plan, decisions),
    )
    if diagnostics is not None:
        diagnostics.gates = gates
    return gates


__all__ = ["MoveDiagnostics", "MoveGates", "evaluate_move_gates"]
