"""A locked team list still lets the operator record that one of its teams cannot come.

The lock protects the list from being changed by mistake or by replanning. A team that is away does
not come whatever the lock says, so the approval stays and covers the remaining teams from now on.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

from tournament_scheduler.season.baseline_overlay import (
    approval_fingerprint,
    approval_placement_fingerprint,
    resolve_approval,
)


def carry_locks_past_absences(
    decisions: Mapping[str, Any],
    before_plan: Mapping[str, Any],
    after_plan: Mapping[str, Any],
    removals: Iterable[Mapping[str, Any]],
) -> tuple[Mapping[str, Any], set[str]]:
    """Return *decisions* with the approvals renewed, and the tournaments they were renewed for.

    An approval is renewed only when the absent teams are all that changed in the tournament.
    """

    absent: dict[str, set[tuple[str, ...]]] = {}
    for removal in removals:
        if removal["absent"]:
            absent.setdefault(str(removal["tournament_id"]), set()).add(_identity(removal["removed_team"]))
    before, after = _by_id(before_plan), _by_id(after_plan)
    records = dict(decisions.get("decisions") or {})
    renewed: set[str] = set()
    for tournament_id, teams in absent.items():
        old, new, record = before[tournament_id], after[tournament_id], records.get(tournament_id) or {}
        if (
            resolve_approval(record, old)["participants_locked"]
            and _teams(old) - teams == _teams(new)
            and approval_placement_fingerprint(old) == approval_placement_fingerprint(new)
        ):
            records[tournament_id] = {**record, "approved_fingerprint": approval_fingerprint(new)}
            renewed.add(tournament_id)
    return ({**decisions, "decisions": records} if renewed else decisions), renewed


def _by_id(plan: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(row.get("id") or ""): row for row in plan.get("tournaments") or []}


def _identity(team: Mapping[str, Any], age_group: Any = "") -> tuple[str, ...]:
    return str(team.get("club") or ""), str(team.get("label") or ""), str(team.get("age_group") or age_group or "")


def _teams(tournament: Mapping[str, Any]) -> set[tuple[str, ...]]:
    return {_identity(team, tournament.get("age_group")) for team in tournament.get("teams") or []}


__all__ = ["carry_locks_past_absences"]
