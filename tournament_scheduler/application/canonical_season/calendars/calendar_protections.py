"""Let an accepted start time follow the club calendar that it came from.

A change protection keeps the planner from undoing an accepted move. The club's own
calendar outranks it: when the club later changes the time of the same booking, the
protected start changes too, and the new start is protected instead.
"""

from __future__ import annotations

from typing import Any, Mapping

from tournament_scheduler.season.change_protections import (
    ACTIVE,
    PLACEMENT_FIELD,
    RELEASED,
    append_change_protections,
    build_move_protections,
)
from tournament_scheduler.season.state import CHANGE_PROTECTIONS_KEY


def protect_calendar_start(
    decisions: Mapping[str, Any],
    *,
    tournament_id: str,
    event: Mapping[str, Any],
    actor: str,
    now: str,
    source_revision: str,
) -> dict[str, Any]:
    """Replace this tournament's active start-time protections that differ from *event*'s start.

    Protections of the date, hall, host and teams are left alone.
    """

    start = str(event["start"])
    request_id = f"calendar:{str(event['fingerprint'])[:12]}"
    records: list[dict[str, Any]] = []
    replaced = False
    for record in decisions.get(CHANGE_PROTECTIONS_KEY) or []:
        item = dict(record)
        if (
            item.get("kind") == PLACEMENT_FIELD
            and item.get("field") == "start_time"
            and item.get("tournament_id") == tournament_id
            and str(item.get("status") or ACTIVE) == ACTIVE
            and str(item.get("value") or "") != start
        ):
            item.update(
                status=RELEASED, released_at=now, released_by=actor,
                release_note=f"The club calendar changed the time to {start} ({request_id})",
            )
            replaced = True
        records.append(item)
    updated = dict(decisions)
    if replaced:
        updated[CHANGE_PROTECTIONS_KEY] = records
        append_change_protections(
            updated,
            build_move_protections(
                tournament_id=tournament_id, changed_fields={"start_time": start}, request_id=request_id, actor=actor,
                note="Follows the club calendar", created_at=now, source_revision=source_revision,
            ),
        )
    return updated


__all__ = ["protect_calendar_start"]
