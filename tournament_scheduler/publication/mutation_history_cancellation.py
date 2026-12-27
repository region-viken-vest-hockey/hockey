"""Replay of batch new-tournament, cancellation, restoration and roster history onto a published projection."""

from __future__ import annotations

from collections import Counter
from typing import Any, Mapping

from tournament_scheduler.publication.baseline import participant_parts, projection_entry


class _BatchHistoryError(RuntimeError):
    """Raised when a batch cancel/restore history entry is malformed."""


def release_cancelled_guests(entry: dict[str, Any], record: Mapping[str, Any]) -> None:
    """Release the guest places that a recorded cancellation released, and drop the guests in them."""

    released = {
        str(place.get("id") or ""): place.get("external_team") or {}
        for place in record.get("released_guest_reservations") or []
        if isinstance(place, Mapping)
    }
    if not released:
        return
    entry["guest_slots"] = [
        {**slot, "status": "released"} if str(slot.get("id") or "") in released else slot
        for slot in entry.get("guest_slots") or []
    ]
    guests = {(str(team.get("club") or ""), str(team.get("label") or "")) for team in released.values() if team}
    entry["participants"] = [
        key for key in entry.get("participants") or [] if tuple(participant_parts(str(key))[:2]) not in guests
    ]


def apply_batch_cancel_restore(
    projection: dict[str, dict[str, Any]],
    details: Mapping[str, Any],
    applied: list[dict[str, Any]],
    *,
    error: type[Exception] = _BatchHistoryError,
) -> None:
    """Apply a batch's cancellations, then its restorations, in recorded order."""

    for key, cancelled, event in (
        ("cancellations", True, "batch_cancel"),
        ("restorations", False, "batch_restore"),
    ):
        for record in details.get(key) or []:
            if not isinstance(record, Mapping):
                raise error(f"batch {key[:-1]} history entry is not an object")
            tournament_id = str(record.get("tournament_id") or "")
            entry = projection.get(tournament_id)
            if entry is None:
                continue
            entry["cancelled"] = cancelled
            entry["cancellation_reason"] = str(record.get("reason") or "") if cancelled else ""
            if cancelled:
                release_cancelled_guests(entry, record)
            applied.append({"event": event, "tournament_id": tournament_id})


def apply_batch_new_tournaments(
    projection: dict[str, dict[str, Any]],
    details: Mapping[str, Any],
    applied: list[dict[str, Any]],
    *,
    error: type[Exception] = _BatchHistoryError,
) -> None:
    """Add each tournament that a batch created. A baseline published later already holds it."""

    for item in details.get("new_tournaments") or []:
        record = item.get("record") if isinstance(item, Mapping) else None
        if not isinstance(record, Mapping) or not record.get("id"):
            raise error("batch new-tournament history is missing the tournament record")
        tournament_id = str(record["id"])
        projection.setdefault(tournament_id, projection_entry(tournament_id, record))
        applied.append({"event": "batch_new_tournament", "tournament_id": tournament_id})


#: Batch operation -> the list that holds one record for each such operation, in order.
_ROSTER_RECORDS = {
    "swap_participants": "swaps",
    "replace_participant": "replacements",
    "add_participant": "additions",
    "remove_participant": "removals",
}


def _roster_records_in_order(details: Mapping[str, Any]) -> list[tuple[str, Any]]:
    """Every roster record of a batch in the order it was applied.

    History without a matching operation list is replayed one kind at a time.
    """

    records = {name: list(details.get(name) or []) for name in _ROSTER_RECORDS.values()}
    order = [
        _ROSTER_RECORDS[str(operation.get("op"))]
        for operation in details.get("operations") or []
        if isinstance(operation, Mapping) and str(operation.get("op")) in _ROSTER_RECORDS
    ]
    if Counter(order) != Counter({name: len(items) for name, items in records.items() if items}):
        order = [name for name, items in records.items() for _ in items]
    remaining = {name: iter(items) for name, items in records.items()}
    return [(name, next(remaining[name])) for name in order]


def apply_batch_roster_changes(
    projection: dict[str, dict[str, Any]],
    details: Mapping[str, Any],
    applied: list[dict[str, Any]],
    *,
    swap: Any,
    replace: Any,
    participant_key: Any,
    error: type[Exception] = _BatchHistoryError,
) -> None:
    """Apply a batch's swaps, replacements, additions and removals in recorded order."""

    for name, record in _roster_records_in_order(details):
        kind = name[:-1]
        if not isinstance(record, Mapping):
            raise error(f"batch {kind} history entry is not an object")
        if name == "swaps":
            swap(projection, record)
            applied.append({"event": "batch_swap"})
            continue
        tournament_id = str(record.get("tournament_id") or "")
        teams = [record.get(field) for field in ("removed_team", "added_team")]
        needed = {"replacements": teams, "additions": teams[1:], "removals": teams[:1]}[name]
        if not tournament_id or not all(isinstance(team, Mapping) for team in needed):
            raise error(f"batch {kind} history is missing tournament id or team")
        entry = projection.get(tournament_id)
        if entry is None and name == "removals":
            continue
        age_group = str(record.get("age_group") or (entry or {}).get("age_group") or "")
        removed, added = (participant_key(team, age_group) if isinstance(team, Mapping) else "" for team in teams)
        replace(entry, removed, added)
        applied.append({"event": f"batch_{kind}", "tournament_id": tournament_id})
