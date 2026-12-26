"""Records of calendar events a person has reviewed and found unrelated to the plan."""

from __future__ import annotations

from typing import Any, Mapping

REVIEWED_CALENDAR_EVENTS_KEY = "reviewed_calendar_events"


def reviewed_events_by_fingerprint(decisions: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Return the current reviews. A changed event has a new fingerprint and needs a new review."""
    return {
        str(record["event_fingerprint"]): dict(record)
        for record in decisions.get(REVIEWED_CALENDAR_EVENTS_KEY) or []
        if isinstance(record, Mapping) and record.get("event_fingerprint")
    }


__all__ = ["REVIEWED_CALENDAR_EVENTS_KEY", "reviewed_events_by_fingerprint"]
