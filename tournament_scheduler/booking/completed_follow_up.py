"""Drop booking follow-up on tournaments that have already been played.

Nobody can confirm, rebook or correct a booking for a day that has passed, so
an operator-facing booking report must not ask for it. The booking facts
(status, authority, intervals, stale reasons, audit buckets) stay as history.
"""

from __future__ import annotations

from typing import Any, Mapping

from tournament_scheduler.planning.completion import is_completed

_NO_ACTION = "none"


def _completed_row(row: Mapping[str, Any]) -> dict[str, Any]:
    """Return a played tournament's row with its facts but nothing to act on."""

    result = {key: value for key, value in row.items() if key != "manual_work"}
    result.update(completed=True, needs_attention=False, follow_up_reasons=[])
    if "calendar_attention" in result:
        result["calendar_attention"] = []
    return result


def without_completed_follow_up(report: Mapping[str, Any] | None, as_of: Any) -> dict[str, Any] | None:
    """Return a copy of a booking-status report that only asks about the future.

    Tournaments and calendar events dated before the ``as_of`` day lose their
    follow-up: attention flag and reasons, manual work, audit action and the
    list of unresolved calendar events. ``counts["needs_attention"]`` follows
    the row flags. Without an ``as_of`` nothing counts as completed.
    """

    if not isinstance(report, Mapping):
        return None
    result = dict(report)
    rows = [
        _completed_row(row) if is_completed(row.get("date"), as_of) else row
        for row in report.get("tournaments") or []
    ]
    completed_ids = {str(row.get("tournament_id") or "") for row in rows if row.get("completed")}
    result["tournaments"] = rows
    result["manual_booking_queue"] = [
        item
        for item in report.get("manual_booking_queue") or []
        if str(item.get("tournament_id") or "") not in completed_ids
    ]
    if completed_ids and "needs_attention" in (counts := report.get("counts") or {}):
        result["counts"] = {**counts, "needs_attention": sum(1 for row in rows if row.get("needs_attention"))}
    audit = report.get("calendar_audit")
    if isinstance(audit, Mapping) and isinstance(audit.get("actions"), Mapping):
        actions = {tid: _NO_ACTION if tid in completed_ids else action for tid, action in audit["actions"].items()}
        result["calendar_audit"] = {**audit, "actions": actions}
    if "unresolved_calendar_events" in report:
        result["unresolved_calendar_events"] = [
            event for event in report["unresolved_calendar_events"] or [] if not is_completed(event.get("date"), as_of)
        ]
    return result
