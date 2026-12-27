"""An agreed start time belongs to the day it was agreed for.

A change protection keeps the planner from undoing an accepted start time. When the tournament has
to move to another day, the old time says nothing about that day, and keeping it would rule out
nearly all free ice. An agreed day, rink or host is not touched: those still have to be released.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from tournament_scheduler.season.change_protections import (
    PLACEMENT_FIELD,
    RELEASED,
    active_change_protections,
)
from tournament_scheduler.season.state import CHANGE_PROTECTIONS_KEY


def _placements(plan: Mapping[str, Any]) -> dict[str, tuple[Any, Any]]:
    return {str(t.get("id") or ""): (t.get("date"), t.get("start_time")) for t in plan.get("tournaments") or []}


def outdated_start_times(
    before_plan: Mapping[str, Any], after_plan: Mapping[str, Any], decisions: Mapping[str, Any]
) -> list[dict[str, Any]]:
    """Return the agreed start times that a move to another day leaves behind."""

    before, after = _placements(before_plan), _placements(after_plan)
    outdated = []
    for protection in active_change_protections(decisions):
        if protection.get("kind") != PLACEMENT_FIELD or protection.get("field") != "start_time":
            continue
        tournament_id = str(protection.get("tournament_id") or "")
        old_day, _old_start = before.get(tournament_id, (None, None))
        new_day, new_start = after.get(tournament_id, (None, None))
        if old_day and new_day and old_day != new_day and new_start and new_start != protection.get("value"):
            outdated.append({
                "protection_id": protection.get("id"),
                "tournament_id": tournament_id,
                "date": old_day,
                "start_time": protection.get("value"),
                "request_id": protection.get("request_id") or "",
            })
    return outdated


def release_start_times(
    decisions: Mapping[str, Any], outdated: list[dict[str, Any]], *, actor: str, now: str
) -> dict[str, Any]:
    """Return *decisions* with the outdated start times released; the input is left alone."""

    if not outdated:
        return dict(decisions)
    released = {item["protection_id"]: item["tournament_id"] for item in outdated}
    return {
        **decisions,
        CHANGE_PROTECTIONS_KEY: [
            {**record, "status": RELEASED, "released_at": now, "released_by": actor,
             "release_reason": f"{released[record['id']]} moved to another day"}
            if record.get("id") in released
            else record
            for record in decisions[CHANGE_PROTECTIONS_KEY]
        ],
    }


def start_time_lines(outdated: Iterable[Mapping[str, Any]]) -> list[str]:
    """Tell the operator which agreed start times a move leaves behind."""

    return [
        f"  {item['tournament_id']}: the start {item['start_time']} was agreed for {item['date']}, so it no longer applies"
        for item in outdated
    ]


def start_times_released_since(before: Mapping[str, Any], after: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The agreed start times that the changes recorded between two states left behind."""

    new_events = (after.get("history") or [])[len(before.get("history") or []):]
    return [item for event in new_events for item in (event.get("details") or {}).get("outdated_start_times") or []]


__all__ = ["outdated_start_times", "release_start_times", "start_time_lines", "start_times_released_since"]
