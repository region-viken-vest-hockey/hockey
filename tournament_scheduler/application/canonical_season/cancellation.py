"""Canonical tournament cancellation as an in-memory plan mutation.

A cancellation is the first-class ``cancelled`` flag on one tournament plus the
release of its active guest reservations. Batch maintenance applies it, and the
booking authority it ends is released after the candidate is accepted (see
``booking.calendar_bookings.release_booking_authority_for_new_cancellations``)."""

from __future__ import annotations

from typing import Any, Iterable, Mapping

from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tournament_scheduler.shape.guest_slots import release_guest_slots_for_cancellation

from .approvals import withdrawn_approval
from .shared import APPROVED_STATUS


def _apply_cancel_to_plan(
    plan: dict[str, Any],
    *,
    tournament_id: str,
    reason: str = "",
    actor: str = "",
    now: str = "",
    final: bool = False,
    held_back: bool = False,
) -> dict[str, Any]:
    """Mark one tournament cancelled in an in-memory plan.

    Cancellation is represented by the first-class ``cancelled`` flag the
    verifier already honours. The full canonical gates decide whether a batch
    containing a cancellation is acceptable; this helper only applies the
    domain fact.

    A cancelled tournament no longer needs ice or any reserved guest place,
    so any active (``open``/``filled``) guest reservation is released as part
    of the same cancellation instead of blocking it -- the cancellation
    already makes clear nothing further will happen there. Cancelling never
    silently resolves the real-world follow-up this implies: the host
    arena and any released guest-reservation holder still have to be told
    directly, which this returns as ``notifications_required`` so the
    operator/report surfaces it instead of losing it.

    ``final`` says that the operator decided this tournament will not be played, rather than
    holding it back until something is settled. The returned record keeps it. A tournament that
    is *held_back* already can still be cancelled for good; any other cancelled one cannot be
    cancelled again.
    """

    tournaments = plan.get("tournaments", []) or []
    target = next((t for t in tournaments if str(t.get("id")) == tournament_id), None)
    if target is None:
        raise SeasonStateError(f"Unknown tournament id in canonical schedule: {tournament_id}")
    if target.get("cancelled") and not (final and held_back):
        raise SeasonStateError(f"Tournament {tournament_id} is already cancelled")

    released_guest_reservations = release_guest_slots_for_cancellation(
        target,
        now=now,
        actor=actor,
        reason="tournament_cancelled",
    )

    target["cancelled"] = True
    if reason:
        target["cancellation_reason"] = reason
    else:
        target.pop("cancellation_reason", None)

    host_club = str(target.get("host_club") or "")
    arena = str(target.get("arena") or "")
    notifications_required = [
        f"Inform host club {host_club!r} (arena {arena!r}) that the "
        f"{target.get('date')} {target.get('age_group')} tournament {tournament_id} is cancelled "
        "and the booked ice is no longer needed."
    ]
    for record in released_guest_reservations:
        holder = str(record.get("reserved_by") or record.get("filled_by") or "")
        note = str(record.get("note") or "")
        external = record.get("external_team") or {}
        external_label = str(external.get("label") or "")
        detail = f"guest reservation {record.get('id')} on {tournament_id}"
        if external_label:
            detail += f" (filled by {external_label!r})"
        if note:
            detail += f" -- {note}"
        notifications_required.append(
            f"Inform {holder or 'the reserving contact'} that their {detail} is released "
            "because the tournament was cancelled."
        )

    return {
        "tournament_id": tournament_id,
        "reason": reason,
        "original_date": target.get("date"),
        "age_group": target.get("age_group"),
        "released_guest_reservations": released_guest_reservations,
        "notifications_required": notifications_required,
        **({"final": True} if final else {}),
    }


def final_cancellation_ids(records: Iterable[Mapping[str, Any]]) -> set[str]:
    """The tournaments that the given cancellation records cancel for good."""

    return {str(record["tournament_id"]) for record in records if record.get("final")}


def cancelled_for_good(plan: Mapping[str, Any], decisions: Mapping[str, Any]) -> set[str]:
    """The cancelled tournaments that the operator decided will not be played.

    The newest recorded cancellation of a tournament decides. Retiring a team cancels its home
    tournaments for good too.
    """

    final: dict[str, bool] = {}
    for event in decisions.get("history") or []:
        details = (event.get("details") if isinstance(event, Mapping) else None) or {}
        for record in details.get("cancellations") or []:
            final[str(record.get("tournament_id") or "")] = bool(record.get("final"))
        for record in details.get("cancelled_hosted") or []:
            final[str(record.get("tournament_id") or "")] = True
    cancelled = {str(row.get("id") or "") for row in plan.get("tournaments") or [] if row.get("cancelled")}
    return {tournament_id for tournament_id in cancelled if final.get(tournament_id)}


def held_back_ids(plan: Mapping[str, Any], decisions: Mapping[str, Any]) -> set[str]:
    """The cancelled tournaments that still wait for a decision: play them, or cancel for good."""

    cancelled = {str(row.get("id") or "") for row in plan.get("tournaments") or [] if row.get("cancelled")}
    return cancelled - cancelled_for_good(plan, decisions)


def withdraw_cancelled_approvals(
    decisions: Mapping[str, Any], cancelled_ids: Iterable[str], *, now: str, actor: str, reason: str
) -> Mapping[str, Any]:
    """Return *decisions* without the approval and locks of the tournaments cancelled for good.

    An approval protects a tournament from being dropped by replanning. It says nothing about a
    tournament that the operator cancels by name, and it must not come back with a restoration.
    """

    records = dict(decisions.get("decisions") or {})
    withdrawn = {
        tournament_id: withdrawn_approval(records[tournament_id], now=now, actor=actor, note=reason)
        for tournament_id in cancelled_ids
        if is_protected(records.get(tournament_id) or {})
    }
    return {**decisions, "decisions": {**records, **withdrawn}} if withdrawn else decisions


def is_protected(record: Mapping[str, Any]) -> bool:
    return bool(
        record.get("status") == APPROVED_STATUS or record.get("placement_locked") or record.get("participants_locked")
    )
