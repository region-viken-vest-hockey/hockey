"""Booked-reality fairness for the teams a batch touches.

Booking state is a function of the placement it describes. A manual assertion
records a specific slot, and calendar association evidence is checked against
the tournament it was linked to. So the before and after projections each run
the booking projection against their own plan and decisions. A tournament that
moves away from its confirmed slot therefore stops counting as booked, instead
of carrying its old evidence into the candidate.

Teams are reported with booked totals and per-half counts before and after, so
half-season deprivation stays visible next to the total.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from tournament_scheduler.booking.calendar_bookings import (
    booking_status_report as _booking_status_report,
)
from tournament_scheduler.participation.club_age_group_fairness import (
    HALVES,
    build_club_age_group_participation_report,
)
from tournament_scheduler.season.state import canonical_state_revision

from .shared import _reconcile_decisions, _resolve_plan_problem


def move_booked_fairness(
    *,
    schedule: Mapping[str, Any],
    decisions: Mapping[str, Any],
    candidate_plan: Mapping[str, Any],
    tournament_id: str,
    problem: Mapping[str, Any] | None,
    now: str,
    before_states: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Booked reality for one placement move, compared with the state it replaces.

    The after decisions are the reconciliation the move write applies, computed on a
    copy so the preview stays read-only. A calendar event belongs to one club, so a move
    can only change booking states at the tournament's old and new host. The other clubs
    keep ``before_states``, which a search over one snapshot computes once.
    """
    before_plan = schedule.get("plan") or {}
    resolved = dict(problem or {})
    projected = {
        **decisions,
        "decisions": _reconcile_decisions(dict(decisions.get("decisions", {})), candidate_plan, now=now),
    }
    before = before_states if before_states is not None else booking_states(before_plan, decisions, resolved)
    hosts = {
        str(tournament.get("host_club") or "")
        for plan in (before_plan, candidate_plan)
        for tournament in plan.get("tournaments") or []
        if str(tournament.get("id") or "") == tournament_id
    }
    after = dict(before)
    for host in sorted(hosts):
        after.update(booking_states(candidate_plan, projected, resolved, host_club=host))
    return _compare(
        before_plan, candidate_plan, _fairness(before_plan, before, resolved),
        _fairness(candidate_plan, after, resolved), [tournament_id],
    )


def impacted_booked_fairness(
    *,
    before_plan: Mapping[str, Any],
    candidate_plan: Mapping[str, Any],
    before_decisions: Mapping[str, Any] | None,
    after_decisions: Mapping[str, Any] | None,
    problem: Mapping[str, Any] | None,
    changed_ids: Sequence[str],
) -> dict[str, Any]:
    resolved = dict(problem or {})
    before = _fairness(before_plan, booking_states(before_plan, before_decisions, resolved), resolved)
    after = _fairness(candidate_plan, booking_states(candidate_plan, after_decisions, resolved), resolved)
    return _compare(before_plan, candidate_plan, before, after, changed_ids)


def _compare(
    before_plan: Mapping[str, Any],
    candidate_plan: Mapping[str, Any],
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    changed_ids: Sequence[str],
) -> dict[str, Any]:
    changed = set(changed_ids)
    impacted_keys = sorted(
        {
            (str(team.get("club") or ""), str(team.get("label") or ""), str(team.get("age_group") or ""))
            for plan in (before_plan, candidate_plan)
            for tournament in plan.get("tournaments") or []
            if str(tournament.get("id") or "") in changed
            for team in tournament.get("teams") or []
        }
    )

    impacted = []
    for key in impacted_keys:
        before_row = before["rows"].get(key, {})
        after_row = after["rows"].get(key, {})
        before_halves = _halves(before_row)
        after_halves = _halves(after_row)
        before_total = int((before_row.get("booked_participations") or {}).get("total", 0))
        after_total = int((after_row.get("booked_participations") or {}).get("total", 0))
        impacted.append(
            {
                "club": key[0],
                "team": key[1],
                "age_group": key[2],
                "before_booked": before_total,
                "after_booked": after_total,
                "delta": after_total - before_total,
                "before_booked_halves": before_halves,
                "after_booked_halves": after_halves,
                "half_delta": {half: after_halves[half] - before_halves[half] for half in HALVES},
                "after_unconfirmed": int((after_row.get("unconfirmed_participations") or {}).get("total", 0)),
                "before_provisional": bool(before_row.get("provisional", False)),
                "after_provisional": bool(after_row.get("provisional", False)),
            }
        )

    return {
        "basis": "booked_reality",
        "booking_evidence": "projected_against_each_plan",
        "provisional": bool(after["provisional"]),
        "impacted_teams": impacted,
        "lowest_booked_per_team_by_age_group": after["lowest_booked_per_team_by_age_group"],
    }


def booking_states(
    plan: Mapping[str, Any],
    decisions: Mapping[str, Any] | None,
    problem: Mapping[str, Any],
    host_club: str | None = None,
) -> dict[str, str]:
    """Return the operational booking state per tournament, optionally for one host club."""

    status = _booking_status_report(problem=problem, plan=plan, decisions=decisions, host_club=host_club)
    return {
        str(row.get("tournament_id") or ""): str(row.get("operational_state") or "")
        for row in status.get("tournaments") or []
    }


def _fairness(plan: Mapping[str, Any], states: Mapping[str, str], problem: Mapping[str, Any]) -> dict[str, Any]:
    report = build_club_age_group_participation_report(
        teams=problem.get("teams") or [],
        tournaments=plan.get("tournaments") or [],
        booking_states=states,
        targets_by_age_group=problem.get("participation_targets_by_age_group") or {},
        split_date=problem.get("christmas_split_date"),
    )
    rows = {(row["club"], row["team"], row["age_group"]): row for row in report["team_rows"]}
    return {
        "rows": rows,
        "provisional": report["provisional"],
        "lowest_booked_per_team_by_age_group": report["lowest_booked_per_team_by_age_group"],
    }


def _halves(row: Mapping[str, Any]) -> dict[str, int]:
    booked = row.get("booked_participations") or {}
    return {half: int(booked.get(half, 0)) for half in HALVES}


def attach_move_booked_fairness(
    snapshot, result: dict[str, Any], tournament_id: str, before_states: dict[str, str] | None = None
) -> None:
    """Add booked reality to a move dry-run computed against *snapshot*.

    Used only if the move was computed against that same revision; a refused or
    unchanged dry-run has no candidate plan and stays unevaluated (provisional).
    """

    if "move_preview" not in result or "plan" not in result:
        return
    previewed_against = result["move_preview"].get("before_canonical_revision")
    if canonical_state_revision(snapshot.schedule, snapshot.decisions) != previewed_against:
        return
    result["move_preview"]["booked_fairness"] = move_booked_fairness(
        schedule=snapshot.schedule,
        decisions=snapshot.decisions,
        candidate_plan=result["plan"],
        tournament_id=tournament_id,
        problem=_resolve_plan_problem(snapshot.schedule, None, snapshot.decisions),
        now=result["updated_at"],
        before_states=before_states,
    )
