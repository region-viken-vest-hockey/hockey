"""An approval lasts when a team is absent from the tournament, or comes back after an absence.

An approval and its locks protect the tournament from being changed by mistake or by replanning.
A team that is away does not come whatever the lock says, so the approval stays and covers the
teams that play from now on.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

from tournament_scheduler.participation.withdrawals import (
    SCOPE_TOURNAMENT,
    active_withdrawals,
    record_scope,
    record_tournament_ids,
    team_identity,
)
from tournament_scheduler.season.baseline_overlay import (
    approval_fingerprint,
    approval_placement_fingerprint,
    resolve_approval,
)

Attendance = Mapping[str, set[tuple[str, str, str]]]


def absent_teams(removals: Iterable[Mapping[str, Any]]) -> Attendance:
    """The teams that the *removals* of one batch record as absent, for each tournament."""

    found: dict[str, set[tuple[str, str, str]]] = {}
    for removal in removals:
        if removal["absent"]:
            found.setdefault(str(removal["tournament_id"]), set()).add(team_identity(removal["removed_team"]))
    return found


def returning_teams(decisions: Mapping[str, Any], released_withdrawal_ids: Iterable[str] | None) -> Attendance:
    """The teams whose absence is released, for each tournament. A team that had left is not among them."""

    found: dict[str, set[tuple[str, str, str]]] = {}
    released = set(released_withdrawal_ids or ())
    for record in active_withdrawals(decisions):
        if str(record.get("id") or "") in released and record_scope(record) == SCOPE_TOURNAMENT:
            for tournament_id in record_tournament_ids(record):
                found.setdefault(str(tournament_id), set()).add(team_identity(record["team"]))
    return found


def renew_approvals(
    decisions: Mapping[str, Any], before_plan: Mapping[str, Any], after_plan: Mapping[str, Any], attendance: Attendance
) -> tuple[Mapping[str, Any], set[str]]:
    """Return *decisions* with the approvals renewed, and the tournaments they were renewed for.

    An approval is renewed only when it was valid and *attendance* is all that changed.
    """

    before, after = _by_id(before_plan), _by_id(after_plan)
    records = dict(decisions.get("decisions") or {})
    renewed: set[str] = set()
    for tournament_id, teams in attendance.items():
        old, new, record = before.get(tournament_id), after.get(tournament_id), records.get(tournament_id) or {}
        if (
            old is not None
            and new is not None
            and resolve_approval(record, old)["approved"]
            and resolve_approval(record, new)["stale"]
            and _teams(old) ^ _teams(new) == teams
            and approval_placement_fingerprint(old) == approval_placement_fingerprint(new)
        ):
            records[tournament_id] = {**record, "approved_fingerprint": approval_fingerprint(new)}
            renewed.add(tournament_id)
    return ({**decisions, "decisions": records} if renewed else decisions), renewed


def open_team_lists(baseline: Mapping[str, Any], renewed: set[str]) -> dict[str, Any]:
    """The locks of *baseline* while this change is checked: the *renewed* team lists are not among them."""

    locks = {
        tournament_id: {**lock, "participants": False} if tournament_id in renewed else lock
        for tournament_id, lock in (baseline.get("locks") or {}).items()
    }
    return {**baseline, "locks": locks}


def _by_id(plan: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(row.get("id") or ""): row for row in plan.get("tournaments") or []}


def _teams(tournament: Mapping[str, Any]) -> set[tuple[str, str, str]]:
    age_group = str(tournament.get("age_group") or "")
    return {team_identity(team, age_group) for team in tournament.get("teams") or []}


__all__ = ["absent_teams", "open_team_lists", "renew_approvals", "returning_teams"]
