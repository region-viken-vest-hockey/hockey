"""Explain a maintenance search that found no repair because of accepted changes.

The solver keeps every accepted change (see ``season/change_protections.py``), so a
repair that would undo one is never offered. When nothing useful is left, the
operator needs to know which accepted changes stand in the way. This module asks
the same bounded question once more without them, and lets
``protection_violations`` name the ones that this answer would undo. That answer is
evidence only: it is never offered as an option.
"""

from __future__ import annotations

from functools import cached_property
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional

from tournament_scheduler.planning.verification import verify_canonical_candidate
from tournament_scheduler.season.change_protections import protection_violations
from tournament_scheduler.stage3.cpsat_maintenance import solve_maintenance_problem
from tournament_scheduler.stage3.maintenance_problem import MaintenanceProblem

BLOCKED_BY_ACCEPTED_CHANGES = "blocked_by_accepted_changes"
BLOCKING_PROTECTIONS_KEY = "blocking_change_protections"


class AcceptedChangeBlockers:
    """The accepted changes that one maintenance question had to keep. Solves at most once."""

    def __init__(
        self, maintenance: MaintenanceProblem, candidate: Mapping[str, Any], problem: Mapping[str, Any]
    ) -> None:
        self._maintenance = maintenance
        self._candidate = candidate
        self._problem = problem

    @cached_property
    def _alternative(self) -> Optional[Mapping[str, Any]]:
        if not self._maintenance.keeps_accepted_changes:
            return None
        solved = solve_maintenance_problem(
            self._maintenance.without_accepted_changes(), self._candidate, self._problem
        )
        return self._candidate if solved.status == "unchanged" else solved.candidate

    @cached_property
    def _verification(self) -> Dict[str, Any]:
        return verify_canonical_candidate(dict(self._alternative or {}), dict(self._problem))

    def refusal(
        self, status: str, *, helps: Callable[[Mapping[str, Any]], bool] = lambda _verification: True
    ) -> Dict[str, Any]:
        """Fields to merge into the rejection of a search that ended as *status*.

        Empty unless accepted changes are the reason. *helps* gets the verification
        of the repair without them and says whether it would fix the finding at
        all. An infeasible scope is explained by whatever makes it feasible.
        """
        if self._alternative is None:
            return {}
        if status != "infeasible" and not (self._verification.get("ok") and helps(self._verification)):
            return {}
        mutable = set(self._maintenance.mutable_tournament_ids)
        blocking = [
            violation
            for violation in protection_violations(self._alternative, self._problem)
            if violation["tournament_id"] in mutable and violation["field"] is None
        ]
        if not blocking:
            return {}
        # A search that ran out of budget has not shown that these changes are in the way.
        reason = {} if status == "budget_exhausted" else {"reason": BLOCKED_BY_ACCEPTED_CHANGES}
        return {**reason, "maintenance_status": status, BLOCKING_PROTECTIONS_KEY: blocking}


def blocked_escalation(rejected: Iterable[Mapping[str, Any]]) -> Optional[Dict[str, Any]]:
    """Escalation for a finding whose only known repairs undo accepted changes, or ``None``."""
    blocking: List[str] = sorted(
        {
            str(violation.get("protection_id") or "")
            for entry in rejected
            if entry.get("reason") == BLOCKED_BY_ACCEPTED_CHANGES
            for violation in entry.get(BLOCKING_PROTECTIONS_KEY) or []
        }
    )
    if not blocking:
        return None
    return {
        "needed": True,
        "reason": BLOCKED_BY_ACCEPTED_CHANGES,
        "blocking_change_protection_ids": blocking,
        "next": "keep the accepted changes, or release the ones that no longer apply and search again",
    }
