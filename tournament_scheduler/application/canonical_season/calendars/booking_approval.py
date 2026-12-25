"""Approval record written by a calendar booking confirmation.

A confirmation re-approves the tournament and records a fresh approval
fingerprint. The operator's participants lock is a separate decision, so it is
carried over only while it still covers the current roster. Re-stamping a lock
over a roster that changed after it was set would silently approve that roster.
"""

from __future__ import annotations

from typing import Any, Iterator, Mapping

from tournament_scheduler.season.baseline_overlay import (
    approval_fingerprint,
    approval_placement_fingerprint,
    resolve_approval,
)

from ..shared import APPROVED_STATUS, STALE_APPROVAL_STATUS

NOT_LOCKED = "not_locked"
LOCK_CURRENT = "lock_current"
ROSTER_UNCHANGED = "stale_placement_only_roster_unchanged"
ROSTER_NOT_PROVEN = "stale_lock_roster_not_proven_unchanged"
REAPPROVAL_REQUIRED = "stale_approval_requires_explicit_reapproval"


def _recorded_slots(decisions: Mapping[str, Any], tournament_id: str) -> Iterator[dict[str, str]]:
    """Yield the date/start slots recorded by this tournament's interval alignments."""

    for entry in decisions.get("history") or []:
        if not isinstance(entry, Mapping) or str(entry.get("tournament_id") or "") != tournament_id:
            continue
        alignment = (entry.get("details") or {}).get("interval_alignment") or {}
        for interval in alignment.values():
            if isinstance(interval, Mapping) and interval.get("date") and interval.get("start_time"):
                yield {"date": str(interval["date"]), "start_time": str(interval["start_time"])}


def resolve_participants_lock(decisions: Mapping[str, Any], tournament: Mapping[str, Any]) -> dict[str, Any]:
    """Return whether the stored lock covers *tournament* as it is before confirmation.

    When the approval is stale, the approved fingerprint covers slot and roster
    together. It is recomputed for the current roster at each previously
    recorded slot: a match proves that only the slot changed. Without a match
    the roster cannot be shown to be the locked one, so the lock is not carried.
    """

    tournament_id = str(tournament.get("id") or "")
    record = (decisions.get("decisions") or {}).get(tournament_id) or {}
    if not record.get("participants_locked"):
        return {"previously_locked": False, "locked": False, "reason": NOT_LOCKED}
    if resolve_approval(record, dict(tournament))["participants_locked"]:
        locked, reason = True, LOCK_CURRENT
    elif record.get("status") == STALE_APPROVAL_STATUS:
        locked, reason = False, REAPPROVAL_REQUIRED
    elif any(
        approval_fingerprint({**tournament, **slot}) == record.get("approved_fingerprint")
        for slot in _recorded_slots(decisions, tournament_id)
    ):
        locked, reason = True, ROSTER_UNCHANGED
    else:
        locked, reason = False, ROSTER_NOT_PROVEN
    return {"previously_locked": True, "locked": locked, "reason": reason}


def confirmed_booking_approval(
    previous: Mapping[str, Any],
    tournament: Mapping[str, Any],
    *,
    participants_locked: bool,
    actor: str,
    approved_at: str,
    note: str,
) -> dict[str, Any]:
    """Return *previous* re-approved and placement-locked for the confirmed *tournament*."""

    record = dict(previous)
    record.update(
        {
            "status": APPROVED_STATUS,
            "placement_locked": True,
            "participants_locked": participants_locked,
            "approved_fingerprint": approval_fingerprint(dict(tournament)),
            "approved_placement_fingerprint": approval_placement_fingerprint(dict(tournament)),
            "approved_at": approved_at,
            "approved_by": actor,
            "note": note,
        }
    )
    for key in ("stale_at", "stale_reason", "unapproved_at", "unapproved_by"):
        record.pop(key, None)
    return record
