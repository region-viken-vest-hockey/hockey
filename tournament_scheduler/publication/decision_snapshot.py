"""Decision-only state retained with each publication, and its comparison.

Approvals, booking evidence, protections and request constraints sit outside the
schedule projection. This module owns their compact snapshot and the diff between
two publications; :mod:`tournament_scheduler.publication.evidence` retains both.
"""

from __future__ import annotations

from typing import Any, Mapping

DECISION_SNAPSHOT_SCHEMA_VERSION = 1

# Verifier code for a booking shorter than the planned rounds need.
PLAYING_TIME_FINDING = "ice_time_playing_minimum"


def _text(value: Any) -> str:
    return str(value or "").strip()


def _normalized_booking_evidence(decisions: Mapping[str, Any]) -> list[dict[str, str]]:
    """Deterministic, detail-preserving booking-evidence records.

    Status alone loses the event/calendar reference that supports a
    ``confirmed_booked`` conclusion, so a changed reference is invisible. Each
    record keeps the identity and supporting fingerprints and is sorted so the
    snapshot is stable across dictionary ordering.
    """

    records: list[dict[str, str]] = []
    for entry in decisions.get("tournament_booking_evidence") or []:
        if not isinstance(entry, Mapping):
            continue
        records.append(
            {
                "tournament_id": _text(entry.get("tournament_id")),
                "evidence_id": _text(entry.get("id")),
                "status": _text(entry.get("status") or entry.get("reason")),
                "reason": _text(entry.get("reason")),
                "event_fingerprint": _text(entry.get("event_fingerprint")),
                "calendar_fingerprint": _text(entry.get("calendar_fingerprint")),
                "checked_at": _text(entry.get("checked_at")),
            }
        )
    return sorted(
        records,
        key=lambda item: (
            item["tournament_id"],
            item["evidence_id"],
            item["status"],
            item["event_fingerprint"],
            item["checked_at"],
        ),
    )


def _playing_time_findings(decisions: Mapping[str, Any]) -> list[str]:
    """Tournament ids whose accepted booking is shorter than the planned playing time.

    Canonical verification stores the finding codes on the accepted booking record.
    Only the actual playing-time shortfall is kept. The governing booking floor
    applies to slot search only, so its older codes are never carried forward.
    """

    records = [
        *(entry for entry in decisions.get("tournament_booking_evidence") or [] if isinstance(entry, Mapping)),
        *(
            entry
            for entry in decisions.get("manual_booking_assertions") or []
            if isinstance(entry, Mapping) and _text(entry.get("status")) == "active"
        ),
    ]
    return sorted(
        {
            _text(entry.get("tournament_id"))
            for entry in records
            if PLAYING_TIME_FINDING in (entry.get("booking_feasibility_warnings") or [])
        }
        - {""}
    )


def _booking_by_tournament(records: Any) -> dict[str, list[dict[str, str]]]:
    grouped: dict[str, list[dict[str, str]]] = {}
    for entry in records or []:
        if not isinstance(entry, Mapping):
            continue
        grouped.setdefault(_text(entry.get("tournament_id")), []).append(dict(entry))
    return grouped


def decision_snapshot(decisions: Mapping[str, Any] | None) -> dict[str, Any]:
    """Compact approval/booking/protection/constraint snapshot.

    Decision-only state is deliberately outside the schedule projection. It is
    snapshotted here so a later republish can report which approvals, booking
    evidence, protections and request constraints changed, without that report
    ever being able to mask a schedule mutation.
    """

    resolved = decisions if isinstance(decisions, Mapping) else {}
    records = records if isinstance(records := resolved.get("decisions"), Mapping) else {}
    approvals: dict[str, Any] = {}
    for tournament_id, record in records.items():
        if not isinstance(record, Mapping):
            continue
        approvals[str(tournament_id)] = {
            "status": _text(record.get("status")),
            "placement_locked": bool(record.get("placement_locked")),
            "participants_locked": bool(record.get("participants_locked")),
            "approved_fingerprint": record.get("approved_fingerprint"),
        }

    def _active_ids(key: str) -> list[str]:
        entries = resolved.get(key) or []
        return sorted(
            _text(entry.get("id"))
            for entry in entries
            if isinstance(entry, Mapping) and _text(entry.get("status") or "active") == "active"
        )

    snapshot = {
        "schema_version": DECISION_SNAPSHOT_SCHEMA_VERSION,
        "approvals": approvals,
        "change_protections": _active_ids("change_protections"),
        "request_constraints": _active_ids("request_constraints"),
        "booking_evidence": _normalized_booking_evidence(resolved),
    }
    findings = _playing_time_findings(resolved)
    if findings:
        snapshot["playing_time_findings"] = findings
    return snapshot


def diff_decision_snapshot(
    before: Mapping[str, Any] | None,
    after: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Compare two decision snapshots, separating evidence-only changes.

    When the previous publication predates the decision snapshot (or was never
    recorded), the comparison is explicitly reported as unavailable rather than
    silently missing, so an operator is never told there were no approval or
    booking changes when none could be checked.
    """

    if not isinstance(before, Mapping):
        return {
            "available": False,
            "reason": "no_previous_decision_snapshot",
            "changed": None,
            "approval_changes": [],
            "booking_changes": [],
            "change_protections": {"added": [], "removed": []},
            "request_constraints": {"added": [], "removed": []},
        }
    after = after if isinstance(after, Mapping) else {}

    before_approvals = before_approvals if isinstance(before_approvals := before.get("approvals"), Mapping) else {}
    after_approvals = after_approvals if isinstance(after_approvals := after.get("approvals"), Mapping) else {}
    approval_changes = [
        {
            "tournament_id": tournament_id,
            "before": before_approvals.get(tournament_id),
            "after": after_approvals.get(tournament_id),
        }
        for tournament_id in sorted(set(before_approvals) | set(after_approvals))
        if before_approvals.get(tournament_id) != after_approvals.get(tournament_id)
    ]

    def _set_diff(key: str) -> dict[str, list[str]]:
        old = set(before.get(key) or [])
        new = set(after.get(key) or [])
        return {"added": sorted(new - old), "removed": sorted(old - new)}

    before_bookings = _booking_by_tournament(before.get("booking_evidence"))
    after_bookings = _booking_by_tournament(after.get("booking_evidence"))
    booking_changes = [
        {
            "tournament_id": tournament_id,
            "before": before_bookings.get(tournament_id, []),
            "after": after_bookings.get(tournament_id, []),
        }
        for tournament_id in sorted(set(before_bookings) | set(after_bookings))
        if before_bookings.get(tournament_id) != after_bookings.get(tournament_id)
    ]

    protections = _set_diff("change_protections")
    constraints = _set_diff("request_constraints")
    return {
        "available": True,
        "reason": None,
        "approval_changes": approval_changes,
        "booking_changes": booking_changes,
        "change_protections": protections,
        "request_constraints": constraints,
        "changed": bool(
            approval_changes
            or booking_changes
            or protections["added"]
            or protections["removed"]
            or constraints["added"]
            or constraints["removed"]
        ),
    }


__all__ = ["DECISION_SNAPSHOT_SCHEMA_VERSION", "PLAYING_TIME_FINDING", "decision_snapshot", "diff_decision_snapshot"]
