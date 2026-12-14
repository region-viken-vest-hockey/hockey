"""Booking/calendar evidence summary for ``booking_reconciliation.json``.

The raw file is large and almost entirely event-table churn; the signal is the
reconciliation counts and the per-tournament classification transitions.
"""

from __future__ import annotations

from typing import Any, Mapping


def _counts(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _classifications(document: Any) -> dict[str, str]:
    rows = document.get("tournaments") if isinstance(document, Mapping) else None
    return {
        str(row.get("tournament_id")): str(row.get("classification") or "")
        for row in rows or []
        if isinstance(row, Mapping) and row.get("tournament_id")
    }


def summarize_booking_evidence(before: Any, after: Any) -> dict[str, Any]:
    """Count deltas and per-tournament status transitions between two documents."""

    old_counts = _counts(before.get("counts") if isinstance(before, Mapping) else None)
    new_counts = _counts(after.get("counts") if isinstance(after, Mapping) else None)
    count_changes = {
        key: {"before": old_counts.get(key), "after": new_counts.get(key)}
        for key in sorted(set(old_counts) | set(new_counts))
        if old_counts.get(key) != new_counts.get(key)
    }
    old_status = _classifications(before)
    new_status = _classifications(after)
    transitions = [
        {"tournament_id": tid, "before": old_status[tid], "after": new_status[tid]}
        for tid in sorted(set(old_status) & set(new_status))
        if old_status[tid] != new_status[tid]
    ]
    return {
        "count_changes": count_changes,
        "status_transitions": transitions,
        "tournaments_added": sorted(set(new_status) - set(old_status)),
        "tournaments_removed": sorted(set(old_status) - set(new_status)),
    }


def booking_has_changes(summary: Mapping[str, Any]) -> bool:
    return any(
        summary.get(key)
        for key in ("count_changes", "status_transitions", "tournaments_added", "tournaments_removed")
    )
