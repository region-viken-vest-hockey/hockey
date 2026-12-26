"""Recognise a booked calendar event by the calendar's own event id after the club edits it.

The event fingerprint is a hash of what the event says, so a new time or title gives a
new fingerprint and the accepted link to the tournament is lost. Most club calendars also
give every event an id that survives an edit. This module is the only reader of that id.

An id counts only when exactly one event of the club has it: a repeating event uses one id
for every occurrence, and one order can cover several bookings. A calendar without ids, or
one that hands out new ids, therefore gives no answer instead of a wrong one.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Iterable, Mapping

from tournament_scheduler.booking.booking_vocabulary import ACTIVE, CALENDAR_BOOKING_ASSOCIATIONS_KEY

SOURCE_EVENT_ID = "source_event_id"

EventKey = tuple[str, str]


def _event_key(row: Mapping[str, Any]) -> EventKey | None:
    # A booking system that reports an order number has no other public event id.
    source_id = str(row.get(SOURCE_EVENT_ID) or row.get("order_id") or "")
    return (str(row.get("club") or ""), source_id) if source_id else None


def events_by_source_id(events: Iterable[Mapping[str, Any]]) -> dict[EventKey, Mapping[str, Any]]:
    """Events that are the only one of their club with their id."""

    found: dict[EventKey, list[Mapping[str, Any]]] = defaultdict(list)
    for event in events:
        if (key := _event_key(event)) is not None:
            found[key].append(event)
    return {key: rows[0] for key, rows in found.items() if len(rows) == 1}


def association_source_id(event: Mapping[str, Any], events: Iterable[Mapping[str, Any]]) -> dict[str, str]:
    """The id field to store on an association to *event*, empty when the id is not usable."""

    key = _event_key(event)
    return {SOURCE_EVENT_ID: key[1]} if key is not None and key in events_by_source_id(events) else {}


def edited_events(
    associations: Iterable[Mapping[str, Any]], events: Iterable[Mapping[str, Any]]
) -> list[tuple[Mapping[str, Any], Mapping[str, Any]]]:
    """Associations whose event no longer reads as accepted, with the event that has its id now."""

    rows = list(events)
    live = {str(event.get("fingerprint") or "") for event in rows}
    by_id = events_by_source_id(rows)
    return [
        (record, by_id[key])
        for record in associations
        if str(record.get("event_fingerprint") or "") not in live
        and (key := _event_key(record)) is not None
        and key in by_id
    ]


def record_source_ids(decisions: dict[str, Any], events: Iterable[Mapping[str, Any]]) -> int:
    """Store the current id on every active association whose event is unchanged; return how many changed.

    Run when fresh evidence arrives, so that bookings accepted before their calendar's ids
    were read can be followed from then on.
    """

    rows = list(events)
    by_id = events_by_source_id(rows)
    ids = {str(event["fingerprint"]): key[1] for key, event in by_id.items()}
    changed = 0
    updated = []
    for record in decisions.get(CALENDAR_BOOKING_ASSOCIATIONS_KEY) or []:
        source_id = ids.get(str(record.get("event_fingerprint") or ""))
        if source_id and record.get("status", ACTIVE) == ACTIVE and record.get(SOURCE_EVENT_ID) != source_id:
            record = {**record, SOURCE_EVENT_ID: source_id}
            changed += 1
        updated.append(record)
    if changed:
        decisions[CALENDAR_BOOKING_ASSOCIATIONS_KEY] = updated
    return changed


__all__ = ["SOURCE_EVENT_ID", "association_source_id", "edited_events", "events_by_source_id", "record_source_ids"]
