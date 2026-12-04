"""Per-host calendar evidence report for slot discovery (informational age).

Age and staleness come from the shared advisory freshness owner, evaluated at one
common observation time. Age never decides feasibility; coverage/trust come from
``booking.calendar_date_support``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping

from .calendars.status import calendar_source_rows, source_attention


def host_evidence(schedule: Mapping[str, Any], source: Mapping[str, Any], host: str, *, now: datetime) -> dict[str, Any]:
    rows = calendar_source_rows(schedule.get("verification_context") or {}, host, now=now)
    return {
        "scope": "host_club",
        "observed_at": now.isoformat(),
        "calendar_status": source["status"],
        "source_trust": source["source_trust"],
        "sources": rows,
        "warnings": source_attention(rows),
    }
