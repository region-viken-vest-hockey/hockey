"""Verification views used when comparing planned tournaments with booked ice.

The governing booking floor (``ice_time_governing_minimum``) matters only when
searching for an empty slot to place a tournament. It is never relevant when
comparing planned tournaments against booked ice time or calendar evidence, so
calendar refresh impact and booking status must not report it (operator rule,
2026-12-21). The code set is owned by ``shape.occupancy.SLOT_SEARCH_ONLY_CODES``.
"""

from __future__ import annotations

from typing import Any

from tournament_scheduler.shape.occupancy import SLOT_SEARCH_ONLY_CODES


def without_slot_search_only(result: dict[str, Any]) -> dict[str, Any]:
    """Drop slot-search-only violations; ``ok`` is recomputed from what remains."""

    violations = [
        item for item in (result.get("violations") or []) if item.get("code") not in SLOT_SEARCH_ONLY_CODES
    ]
    return {**result, "violations": violations, "ok": not violations}
