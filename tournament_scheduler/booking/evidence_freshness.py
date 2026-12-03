"""Read-only calendar provenance age; never a booking/trust validity rule."""

from __future__ import annotations

import math
import os
from datetime import datetime, timezone
from typing import Any


def evidence_freshness(timestamp: str | None, *, now: datetime | None = None) -> dict[str, Any]:
    """Describe scrape age with a configurable advisory threshold (default 24h).

    Legacy naive timestamps were written in local time, so preserve that timezone
    convention rather than silently interpreting them as UTC. Missing/invalid or
    future timestamps are unknown evidence, never fresh evidence.
    """
    threshold = float(os.environ.get("RVV_CALENDAR_STALE_HOURS", "24"))
    if not math.isfinite(threshold) or threshold < 0:
        raise ValueError("RVV_CALENDAR_STALE_HOURS must be a finite non-negative number")
    age = None
    reason = "scrape_time_missing"
    if timestamp:
        try:
            scraped = datetime.fromisoformat(timestamp)
            current = now or datetime.now(timezone.utc)
            if scraped.tzinfo is None:
                current = current.astimezone().replace(tzinfo=None)
            seconds = (current - scraped).total_seconds()
            if seconds >= 0:
                age = seconds / 3600
                reason = "stale_calendar_evidence" if age > threshold else "fresh"
            else:
                reason = "scrape_time_in_future"
        except (ValueError, TypeError):
            reason = "scrape_time_invalid"
    return {
        "last_scraped_at": timestamp or None,
        "age_hours": round(age, 2) if age is not None else None,
        "stale_after_hours": threshold,
        "stale": age > threshold if age is not None else None,
        "freshness_reason": reason,
    }
