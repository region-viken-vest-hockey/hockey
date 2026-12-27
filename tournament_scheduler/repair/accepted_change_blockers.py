"""Explain a maintenance search that found no repair because of accepted changes.

The solver keeps every accepted change (see ``season/change_protections.py``), so a
repair that would undo one is never offered. When nothing useful is left, the
operator needs to know which accepted changes stand in the way. This module asks
the same bounded question once more without them, and lets
``protection_violations`` name the ones that this answer would undo.

That answer covers whole age groups, so it may undo changes that have nothing to
do with the finding. A change is therefore named only after a further search has
shown that releasing the named ones, and keeping all others, gives a repair that
would be offered, and that each of them is needed for it. These answers are
evidence only and are never offered as options.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, FrozenSet, Iterable, List, Mapping, Optional, Tuple

from tournament_scheduler.planning.verification import verify_canonical_candidate
from tournament_scheduler.season.change_protections import active_change_protections, protection_violations
from tournament_scheduler.season.state import CHANGE_PROTECTIONS_KEY
from tournament_scheduler.stage3.cpsat_maintenance import solve_maintenance_problem
from tournament_scheduler.stage3.maintenance_problem import MaintenanceProblem

BLOCKED_BY_ACCEPTED_CHANGES = "blocked_by_accepted_changes"
BLOCKING_PROTECTIONS_KEY = "blocking_change_protections"

# (repaired candidate, its verification) -> would the family offer it for the finding?
Offers = Callable[[Mapping[str, Any], Mapping[str, Any]], bool]
Answer = Tuple[Mapping[str, Any], Dict[str, Any]]


class AcceptedChangeBlockers:
    """The accepted changes that one maintenance question had to keep."""

    def __init__(
        self, maintenance: MaintenanceProblem, candidate: Mapping[str, Any], problem: Mapping[str, Any]
    ) -> None:
        self._maintenance = maintenance
        self._candidate = candidate
        self._problem = problem
        self._answers: Dict[FrozenSet[str], Optional[Answer]] = {}

    def _answer(self, released: FrozenSet[str]) -> Optional[Answer]:
        """The solver's answer when only the *released* accepted changes may be undone."""
        if released not in self._answers:
            kept = [
                record
                for record in active_change_protections(self._problem)
                if str(record.get("id") or "") not in released
            ]
            question = self._maintenance.keeping(self._candidate, {**self._problem, CHANGE_PROTECTIONS_KEY: kept})
            solved = solve_maintenance_problem(question, self._candidate, self._problem)
            result = self._candidate if solved.status == "unchanged" else solved.candidate
            self._answers[released] = (
                None if result is None else (result, verify_canonical_candidate(dict(result), dict(self._problem)))
            )
        return self._answers[released]

    def refusal(self, status: str, *, offers: Offers) -> Dict[str, Any]:
        """Fields to merge into the rejection of a search that ended as *status*.

        Empty unless releasing the named accepted changes is shown to help. An
        infeasible scope is explained by whatever makes it feasible again.
        """
        if not self._maintenance.keeps_accepted_changes:
            return {}

        def helps(released: FrozenSet[str]) -> bool:
            answer = self._answer(released)
            if answer is None:
                return False
            return status == "infeasible" or (bool(answer[1].get("ok")) and offers(*answer))

        everything = frozenset(str(record.get("id") or "") for record in active_change_protections(self._problem))
        free = self._answer(everything)
        if free is None or not helps(everything):
            return {}
        mutable = set(self._maintenance.mutable_tournament_ids)
        undone = [
            violation
            for violation in protection_violations(free[0], self._problem)
            if violation["tournament_id"] in mutable and violation["field"] is None
        ]
        named = frozenset(str(violation["protection_id"] or "") for violation in undone)
        if not named or not helps(named):
            return {}
        for protection_id in sorted(named):
            if len(named) > 1 and helps(named - {protection_id}):
                named -= {protection_id}
        blocking = [violation for violation in undone if str(violation["protection_id"] or "") in named]
        # A search that ran out of budget has not shown that no repair keeps these changes.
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
